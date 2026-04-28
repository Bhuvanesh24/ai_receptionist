"""
Multi-Clinic AI Voice Receptionist
Stack: Pipecat + Sarvam (STT + TTS) + Groq/Llama + Exotel (Telephony)

Run:
  python agent.py                                    ← standalone single-clinic mode
  (or imported and called via telephony_bridge.py)  ← multi-clinic mode

Environment variables (.env):
  SARVAM_API_KEY=your_sarvam_key
  GROQ_API_KEY=your_groq_key
"""

import asyncio
import json
import os
from dotenv import load_dotenv

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService, Language
from pipecat.transports.websocket.server import (
    WebsocketServerParams,
    WebsocketServerTransport,
)
from pipecat.frames.frames import LLMContextFrame, StartFrame
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.serializers.exotel import ExotelFrameSerializer

from system_prompt import generate_system_prompt
from tools import make_tools

load_dotenv()


class LazyExotelSerializer(FrameSerializer):
    """
    Captures stream_sid from Exotel's 'start' event, then delegates to
    ExotelFrameSerializer. Needed because stream_sid is only known at
    WebSocket connect time, not at transport init time.
    """

    def __init__(self):
        super().__init__(params=None)
        self._inner: ExotelFrameSerializer | None = None
        self._start_frame: StartFrame | None = None

    async def setup(self, frame: StartFrame):
        self._start_frame = frame
        if self._inner:
            await self._inner.setup(frame)

    async def serialize(self, frame):
        if self._inner is None:
            return None
        return await self._inner.serialize(frame)

    async def deserialize(self, data: str | bytes):
        raw = data if isinstance(data, str) else data.decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw)
        except Exception:
            return None

        event = msg.get("event")

        if event == "connected":
            return None

        if event == "start":
            print(f"[Exotel] start event raw: {raw[:300]}")
            stream_sid = msg.get("start", {}).get("streamSid") or msg.get("streamSid", "")
            call_sid = msg.get("start", {}).get("callSid") or msg.get("callSid")
            print(f"[Exotel] streamSid={stream_sid} callSid={call_sid}")
            self._inner = ExotelFrameSerializer(stream_sid=stream_sid, call_sid=call_sid)
            if self._start_frame:
                await self._inner.setup(self._start_frame)
            return None

        if self._inner is None:
            return None

        return await self._inner.deserialize(data)


async def run_pipeline(clinic_config: dict):
    """
    Builds and runs one Pipecat pipeline for one clinic / one call.
    clinic_config keys: name, voice_id, voice_pace, clinic_id, doctors, open_time, close_time, etc.
    Voice is fixed for the entire call — loaded once from clinic_config.
    """
    voice_id = clinic_config.get("voice_id", "priya")
    voice_pace = float(clinic_config.get("voice_pace", 0.95))
    clinic_id = clinic_config.get("clinic_id")

    # ── Transport (WebSocket — telephony bridge connects here) ──────────────
    transport = WebsocketServerTransport(
        params=WebsocketServerParams(
            host="0.0.0.0",
            port=8765,
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
            vad_audio_passthrough=True,
            serializer=LazyExotelSerializer(),
        )
    )

    # ── Speech-to-Text: Sarvam Saarika v2.5 (Tamil) ─────────────────────────
    stt = SarvamSTTService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamSTTService.Settings(
            model="saarika:v2.5",
            language="ta-IN",
        ),
    )

    # ── LLM: Groq / Llama 3.3 70B ───────────────────────────────────────────
    llm = OpenAILLMService(
        api_key=os.getenv("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
        settings=OpenAILLMService.Settings(
            model="llama-3.3-70b-versatile",
        ),
    )

    # ── Text-to-Speech: Sarvam Bulbul v3 — voice fixed from clinic config ───
    tts = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamTTSService.Settings(
            model="bulbul:v3",
            voice=voice_id,      # loaded from DB once — same for entire call
            language=Language.TA,
            pace=voice_pace,
            temperature=0.65,
        ),
    )

    # ── Dynamic system prompt from clinic config ─────────────────────────────
    system_prompt = generate_system_prompt(clinic_config)

    # ── Tool handlers + schema bound to this clinic ──────────────────────────
    handlers, tools_schema = make_tools(clinic_id)

    # ── LLM Context ──────────────────────────────────────────────────────────
    messages = [{"role": "user", "content": "Start the call with your Tamil greeting."}]
    context = LLMContext(
        [{"role": "system", "content": system_prompt}] + messages,
        tools=tools_schema,
    )
    context_aggregator = LLMContextAggregatorPair(context)

    for fn_name, handler in handlers.items():
        llm.register_function(fn_name, handler)

    # ── Pipeline ─────────────────────────────────────────────────────────────
    pipeline = Pipeline([
        transport.input(),
        stt,
        context_aggregator.user(),
        llm,
        tts,
        transport.output(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            allow_interruptions=True,
            enable_metrics=True,
        ),
    )

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        print(f"[{clinic_config['name']}] Caller connected: {client}")
        await task.queue_frames([LLMContextFrame(context)])

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(transport, client):
        print(f"[{clinic_config['name']}] Call ended: {client}")
        await task.cancel()

    runner = PipelineRunner()
    await runner.run(task)


async def run_pipeline_ws(clinic_config: dict, exotel_ws):
    """
    Bridge-mode: called per incoming call from telephony_bridge.
    Starts a Pipecat pipeline on an ephemeral port, then proxies
    the Exotel WebSocket to it so each call is fully isolated.
    Voice is loaded from clinic_config and stays fixed for the entire call.
    """
    import socket
    import websockets as ws_lib

    # Allocate a free port for this call's pipeline
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    voice_id = clinic_config.get("voice_id", "priya")
    voice_pace = float(clinic_config.get("voice_pace", 0.95))
    clinic_id = clinic_config.get("clinic_id")

    async def _pipeline():
        transport = WebsocketServerTransport(
            params=WebsocketServerParams(
                host="127.0.0.1",
                port=port,
                audio_in_enabled=True,
                audio_out_enabled=True,
                vad_enabled=True,
                vad_analyzer=SileroVADAnalyzer(),
                vad_audio_passthrough=True,
                serializer=LazyExotelSerializer(),
            )
        )
        stt = SarvamSTTService(
            api_key=os.getenv("SARVAM_API_KEY"),
            settings=SarvamSTTService.Settings(model="saarika:v2.5", language="ta-IN"),
        )
        llm = OpenAILLMService(
            api_key=os.getenv("GROQ_API_KEY"),
            base_url="https://api.groq.com/openai/v1",
            settings=OpenAILLMService.Settings(model="llama-3.3-70b-versatile"),
        )
        tts = SarvamTTSService(
            api_key=os.getenv("SARVAM_API_KEY"),
            settings=SarvamTTSService.Settings(
                model="bulbul:v3",
                voice=voice_id,
                language=Language.TA,
                pace=voice_pace,
                temperature=0.65,
            ),
        )
        system_prompt = generate_system_prompt(clinic_config)
        handlers, tools_schema = make_tools(clinic_id)
        messages = [{"role": "user", "content": "Start the call with your Tamil greeting."}]
        context = LLMContext(
            [{"role": "system", "content": system_prompt}] + messages,
            tools=tools_schema,
        )
        context_aggregator = LLMContextAggregatorPair(context)
        for fn_name, handler in handlers.items():
            llm.register_function(fn_name, handler)
        pipeline = Pipeline([
            transport.input(), stt, context_aggregator.user(),
            llm, tts, transport.output(), context_aggregator.assistant(),
        ])
        task = PipelineTask(pipeline, params=PipelineParams(allow_interruptions=True))

        @transport.event_handler("on_client_connected")
        async def on_connected(transport, client):
            await task.queue_frames([LLMContextFrame(context)])

        @transport.event_handler("on_client_disconnected")
        async def on_disconnected(transport, client):
            await task.cancel()

        await PipelineRunner().run(task)

    pipeline_task = asyncio.create_task(_pipeline())

    # Retry connecting to the pipeline server (it starts up in ~100-200ms)
    agent_ws_conn = None
    for _ in range(20):
        try:
            agent_ws_conn = await ws_lib.connect(f"ws://127.0.0.1:{port}")
            break
        except Exception:
            await asyncio.sleep(0.1)

    if agent_ws_conn is None:
        print(f"[WS Proxy] Failed to connect to pipeline on port {port}")
        pipeline_task.cancel()
        return

    try:
        async def exotel_to_agent():
            try:
                while True:
                    msg = await exotel_ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    if "text" in msg:
                        await agent_ws_conn.send(msg["text"])
                    elif "bytes" in msg:
                        await agent_ws_conn.send(msg["bytes"])
            except Exception:
                pass
            finally:
                await agent_ws_conn.close()

        async def agent_to_exotel():
            try:
                async for msg in agent_ws_conn:
                    if isinstance(msg, str):
                        await exotel_ws.send_text(msg)
                    else:
                        await exotel_ws.send_bytes(msg)
            except Exception:
                pass

        done, pending = await asyncio.wait(
            [asyncio.create_task(exotel_to_agent()), asyncio.create_task(agent_to_exotel())],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()
    except Exception as e:
        print(f"[WS Proxy] Error: {e}")
    finally:
        pipeline_task.cancel()


def _load_skandha_config() -> dict:
    """Fallback config for standalone single-clinic testing (no DB needed)."""
    return {
        "clinic_id": 1,
        "name": "Skandha Clinic",
        "voice_id": "priya",
        "voice_pace": 0.95,
        "open_time": "09:30",
        "close_time": "22:00",
        "lunch_start": "13:00",
        "lunch_end": "14:00",
        "working_days": '["Mon","Tue","Wed","Thu","Fri","Sat"]',
        "doctors": [
            {
                "name": "Dr. Bala",
                "specialty": "General Practitioner",
                "available_days": '["Mon","Wed","Fri","Sat"]',
                "slot_minutes": 10,
                "followup_minutes": 20,
            },
            {
                "name": "Dr. Naveen",
                "specialty": "Dermatologist (Skin Specialist)",
                "available_days": '["Tue","Thu","Sat"]',
                "slot_minutes": 10,
                "followup_minutes": 30,
            },
        ],
    }


if __name__ == "__main__":
    # Standalone mode: seed DB with Skandha Clinic if empty, then run pipeline
    from database import init_db, SessionLocal
    from models import Clinic, Doctor, User
    from auth import hash_password

    init_db()

    db = SessionLocal()
    try:
        if not db.query(Clinic).first():
            clinic = Clinic(
                name="Skandha Clinic",
                phone_number=os.getenv("EXOTEL_PHONE_NUMBER", "0000000000"),
                specialty="General + Dermatology",
                voice_id="priya",
                voice_pace=0.95,
            )
            db.add(clinic)
            db.flush()

            db.add(Doctor(
                clinic_id=clinic.id,
                name="Dr. Bala",
                specialty="General Practitioner",
                available_days='["Mon","Wed","Fri","Sat"]',
                slot_minutes=10,
                followup_minutes=20,
            ))
            db.add(Doctor(
                clinic_id=clinic.id,
                name="Dr. Naveen",
                specialty="Dermatologist (Skin Specialist)",
                available_days='["Tue","Thu","Sat"]',
                slot_minutes=10,
                followup_minutes=30,
            ))

            db.add(User(
                clinic_id=clinic.id,
                email="admin@skandhaclinic.com",
                hashed_password=hash_password("admin123"),
                role="admin",
            ))
            db.commit()
            print("[DB] Skandha Clinic seeded.")
    finally:
        db.close()

    asyncio.run(run_pipeline(_load_skandha_config()))
