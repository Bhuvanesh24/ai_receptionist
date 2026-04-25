"""
Skandha Clinic — Tamil AI Voice Receptionist
Stack: Pipecat + Sarvam (STT + TTS) + Claude + Exotel/Plivo (Telephony)

Install:
  pip install pipecat-ai[sarvam,anthropic,silero] python-dotenv fastapi uvicorn

Environment variables (.env):
  SARVAM_API_KEY=your_sarvam_key
  ANTHROPIC_API_KEY=your_anthropic_key
  EXOTEL_SID=your_exotel_sid
  EXOTEL_TOKEN=your_exotel_token
"""

import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.openai_llm_context import OpenAILLMContext
from pipecat.services.anthropic import AnthropicLLMService
from pipecat.services.sarvam import SarvamSTTService, SarvamTTSService
from pipecat.transports.network.websocket_server import (
    WebsocketServerParams,
    WebsocketServerTransport,
)
from pipecat.frames.frames import LLMMessagesFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.sarvam.tts import Language

load_dotenv()

SYSTEM_PROMPT = Path("system_prompt.txt").read_text(encoding="utf-8")


async def run_clinic_receptionist():
    """
    Main voice agent pipeline for Skandha Clinic.
    Listens via WebSocket (telephony bridge sends audio here),
    transcribes in Tamil with Sarvam STT,
    reasons with Claude,
    speaks back in Tamil with Sarvam TTS (voice: Kavitha = 'priya').
    """

    # ── Transport (WebSocket — telephony bridge connects here) ──────────────
    transport = WebsocketServerTransport(
        params=WebsocketServerParams(
            host="0.0.0.0",
            port=8765,
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),   # detects when caller stops speaking
            vad_audio_passthrough=True,
        )
    )

    # ── Speech-to-Text: Sarvam Saarika v2.5 (Tamil) ─────────────────────────
    stt = SarvamSTTService(
        api_key=os.getenv("SARVAM_API_KEY"),
        model="saarika:v2.5",
        language="ta-IN",           # Tamil — auto-detects Tamil/English mix
    )

    # ── LLM: Claude (with Anthropic SDK) ────────────────────────────────────
    llm = AnthropicLLMService(
        api_key=os.getenv("ANTHROPIC_API_KEY"),
        model="claude-sonnet-4-20250514",
    )

    # ── Text-to-Speech: Sarvam Bulbul v3 (Tamil, Kavitha voice = 'priya') ───
    # 'priya' is recommended as the best female voice for Tamil (ta-IN).
    # Other good Tamil options: 'ishita' (warm), 'ratan' (male).
    tts = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        model="bulbul:v3",
        voice_id="priya",
        params=SarvamTTSService.InputParams(
            language=Language.TA,   # ta-IN Tamil
            pace=0.95,              # Slightly slower — clearer for phone calls
            temperature=0.65,       # Natural variation, not too robotic
        ),
    )

    # ── LLM Context (system prompt + conversation history) ──────────────────
    messages = [
        {
            "role": "user",
            "content": "Start the call with your Tamil greeting.",
        }
    ]
    context = OpenAILLMContext(messages, system=SYSTEM_PROMPT)
    context_aggregator = llm.create_context_aggregator(context)

    # ── Appointment booking tool (called by LLM when needed) ─────────────────
    # Register as a Claude tool — Claude will call this when it has all details
    # In production, this writes to Google Calendar / your booking DB
    llm.register_function("book_appointment", handle_book_appointment)
    llm.register_function("take_message", handle_take_message)

    # ── Pipeline: audio in → STT → LLM → TTS → audio out ───────────────────
    pipeline = Pipeline([
        transport.input(),          # Caller's audio comes in
        stt,                        # Tamil speech → text
        context_aggregator.user(),  # Add to conversation history
        llm,                        # Claude decides what to say + calls tools
        tts,                        # Response text → Tamil speech
        transport.output(),         # Play audio back to caller
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        PipelineParams(
            allow_interruptions=True,   # Caller can interrupt Kavitha mid-sentence
            enable_metrics=True,
        ),
    )

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        print(f"[Skandha] Caller connected: {client}")
        # Trigger Kavitha's opening greeting immediately
        await task.queue_frames([
            LLMMessagesFrame(messages)
        ])

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(transport, client):
        print(f"[Skandha] Call ended: {client}")
        await task.cancel()

    runner = PipelineRunner()
    await runner.run(task)


# ── Tool handlers called by Claude ──────────────────────────────────────────

async def handle_book_appointment(
    function_name, tool_call_id, args, llm, context, result_callback
):
    """
    Claude calls this when it has collected all booking details.
    In production: write to Google Calendar, send SMS confirmation via Exotel.
    """
    patient_name = args.get("patient_name")
    doctor = args.get("doctor")
    date = args.get("date")
    time = args.get("time")
    phone = args.get("phone")

    print(f"[Booking] {patient_name} → {doctor} on {date} at {time} ({phone})")

    # TODO: Google Calendar API call goes here
    # calendar_service.events().insert(calendarId='primary', body={...}).execute()

    # TODO: Send SMS confirmation via Exotel/Twilio
    # send_sms(phone, f"Skandha Clinic: {patient_name}, your appointment with {doctor} is confirmed for {date} at {time}.")

    await result_callback({
        "status": "confirmed",
        "message": f"Appointment booked for {patient_name} with {doctor} on {date} at {time}."
    })


async def handle_take_message(
    function_name, tool_call_id, args, llm, context, result_callback
):
    """
    Takes a message for the doctor when they're unavailable.
    In production: send email/WhatsApp notification to clinic.
    """
    caller_name = args.get("caller_name")
    phone = args.get("phone")
    message = args.get("message")

    print(f"[Message] From {caller_name} ({phone}): {message}")

    # TODO: Send WhatsApp message to clinic via WhatsApp Business API
    # notify_clinic(f"Message from {caller_name} ({phone}): {message}")

    await result_callback({
        "status": "noted",
        "message": f"Message taken for Dr. Mohanasundaram from {caller_name}."
    })


# ── Claude tool definitions (passed to LLM) ─────────────────────────────────
# Add these to your AnthropicLLMService initialisation in production:

TOOLS = [
    {
        "name": "book_appointment",
        "description": "Book an appointment for a patient at Skandha Clinic",
        "input_schema": {
            "type": "object",
            "properties": {
                "patient_name": {"type": "string", "description": "Patient's full name"},
                "doctor": {"type": "string", "enum": ["Dr. Mohanasundaram", "Dr. Vasanthi"]},
                "date": {"type": "string", "description": "Appointment date e.g. 'Monday 28th April'"},
                "time": {"type": "string", "description": "Appointment time e.g. '10:00 AM'"},
                "phone": {"type": "string", "description": "Patient's mobile number"},
            },
            "required": ["patient_name", "doctor", "date", "time", "phone"],
        },
    },
    {
        "name": "take_message",
        "description": "Record a message for the doctor when they are unavailable",
        "input_schema": {
            "type": "object",
            "properties": {
                "caller_name": {"type": "string"},
                "phone": {"type": "string"},
                "message": {"type": "string", "description": "What the patient wants to communicate"},
            },
            "required": ["caller_name", "phone", "message"],
        },
    },
]


if __name__ == "__main__":
    asyncio.run(run_clinic_receptionist())
