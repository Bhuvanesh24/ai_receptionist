"""
Multi-Clinic Exotel Telephony Bridge
-------------------------------------
Receives inbound calls from Exotel, identifies the clinic by called number,
streams audio via WebSocket to a per-call Pipecat voice pipeline.

Run:
  uvicorn telephony_bridge:app --host 0.0.0.0 --port 8000
  ngrok http 8000  ← paste ngrok URL into Exotel AppLet webhook

Environment variables (.env):
  EXOTEL_API_KEY=your_api_key
  EXOTEL_API_TOKEN=your_api_token
  EXOTEL_ACCOUNT_SID=your_account_sid
  EXOTEL_PHONE_NUMBER=0XXXXXXXXXX
  AGENT_WS_BASE_URL=wss://your-domain.com   ← base (no path)
  JWT_SECRET=your_secret
  SARVAM_API_KEY=your_sarvam_key
  GROQ_API_KEY=your_groq_key
"""

import asyncio
import json
import os

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Form, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from database import get_db, init_db, SessionLocal
from models import Clinic, Doctor

load_dotenv()

EXOTEL_API_KEY   = os.getenv("EXOTEL_API_KEY")
EXOTEL_API_TOKEN = os.getenv("EXOTEL_API_TOKEN")
EXOTEL_SID       = os.getenv("EXOTEL_ACCOUNT_SID")
EXOTEL_FROM      = os.getenv("EXOTEL_PHONE_NUMBER")
AGENT_WS_BASE    = os.getenv("AGENT_WS_BASE_URL", "wss://your-domain.com")

app = FastAPI()

from clinic_router import router as clinic_api_router
from admin_router import router as admin_router

app.include_router(clinic_api_router)
app.include_router(admin_router)


@app.on_event("startup")
def on_startup():
    init_db()
    from scheduler import start_scheduler
    start_scheduler()
    print("[Bridge] Database initialised.")


# ── Clinic config loader ──────────────────────────────────────────────────────

def load_clinic_config(clinic_id: int) -> dict | None:
    db = SessionLocal()
    try:
        clinic = db.query(Clinic).filter_by(id=clinic_id).first()
        if not clinic:
            return None
        doctors = db.query(Doctor).filter_by(clinic_id=clinic_id).all()
        return {
            "clinic_id": clinic.id,
            "name": clinic.name,
            "phone_number": clinic.phone_number,
            "specialty": clinic.specialty,
            "working_days": clinic.working_days,
            "open_time": clinic.open_time,
            "close_time": clinic.close_time,
            "lunch_start": clinic.lunch_start,
            "lunch_end": clinic.lunch_end,
            "voice_id": clinic.voice_id,
            "voice_pace": clinic.voice_pace,
            "doctors": [
                {
                    "name": d.name,
                    "specialty": d.specialty,
                    "available_days": d.available_days,
                    "slot_minutes": d.slot_minutes,
                    "followup_minutes": d.followup_minutes,
                }
                for d in doctors
            ],
        }
    finally:
        db.close()


# ── Incoming call webhook ─────────────────────────────────────────────────────

@app.api_route("/call/incoming", methods=["GET", "POST"])
async def handle_incoming_call(request: Request):
    params = dict(request.query_params)
    if request.method == "POST":
        form = await request.form()
        params.update(dict(form))

    caller = params.get("From") or params.get("CallFrom", "Unknown")
    called = params.get("To") or params.get("CallTo") or EXOTEL_FROM or ""
    call_sid = params.get("CallSid", "")

    print(f"[Incoming] From {caller} → {called} | SID: {call_sid}")

    db = SessionLocal()
    try:
        clinic = db.query(Clinic).filter_by(phone_number=called).first()
        # Fallback: try without country prefix
        if clinic is None and called.startswith("+91"):
            clinic = db.query(Clinic).filter_by(phone_number=called[3:]).first()
        if clinic is None and called.startswith("0"):
            clinic = db.query(Clinic).filter_by(phone_number="91" + called[1:]).first()
    finally:
        db.close()

    if clinic is None:
        print(f"[Incoming] No clinic found for number {called} — rejecting call")
        return PlainTextResponse(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Reject/></Response>',
            media_type="text/xml",
        )

    ws_url = f"{AGENT_WS_BASE}/ws/{clinic.id}/{call_sid}"
    exoml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Connect>
    <Stream url="{ws_url}">
      <Parameter name="caller_number" value="{caller}" />
      <Parameter name="call_sid" value="{call_sid}" />
      <Parameter name="clinic_id" value="{clinic.id}" />
      <Parameter name="clinic_name" value="{clinic.name}" />
    </Stream>
  </Connect>
</Response>"""

    print(f"[Incoming] Routing to clinic={clinic.name} ws={ws_url}")
    return PlainTextResponse(content=exoml, media_type="text/xml")


# ── Call status webhook ───────────────────────────────────────────────────────

@app.post("/call/status")
async def call_status(
    CallSid: str = Form(default=""),
    Status: str = Form(default=""),
    Duration: str = Form(default="0"),
    From: str = Form(default=""),
):
    print(f"[Status] {CallSid} | {From} | {Status} | {Duration}s")
    return PlainTextResponse("OK")


# ── Per-call WebSocket endpoint ───────────────────────────────────────────────

@app.websocket("/ws/{clinic_id}/{call_sid}")
async def per_call_websocket(ws: WebSocket, clinic_id: int, call_sid: str):
    """
    Each call gets its own WebSocket connection and its own Pipecat pipeline.
    Voice is loaded from DB and stays fixed for this entire call.
    """
    await ws.accept()
    print(f"[WS] Call connected: clinic={clinic_id} call_sid={call_sid}")

    clinic_config = load_clinic_config(clinic_id)
    if clinic_config is None:
        print(f"[WS] Clinic {clinic_id} not found — closing")
        await ws.close()
        return

    print(f"[WS] Starting pipeline for {clinic_config['name']} with voice={clinic_config['voice_id']}")

    try:
        from agent import run_pipeline_ws
        await run_pipeline_ws(clinic_config, ws)
    except Exception as e:
        print(f"[WS] Pipeline error: {e}")
    finally:
        print(f"[WS] Call ended: clinic={clinic_id} call_sid={call_sid}")


# ── Health check ──────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    db = SessionLocal()
    try:
        clinic_count = db.query(Clinic).count()
    finally:
        db.close()
    return {"status": "ok", "clinics": clinic_count}


# ── SMS helpers ───────────────────────────────────────────────────────────────

async def send_sms_confirmation(
    to_number: str, patient_name: str, doctor: str, date: str, time: str, token: int = 0
):
    message_body = (
        f"வணக்கம் {patient_name}!\n"
        f"Appointment confirmed.\n"
        f"Token No: {token}\n"
        f"Doctor: {doctor}\n"
        f"Date: {date} at {time}\n"
        f"Please arrive 5 minutes early."
    )

    url = f"https://api.exotel.com/v1/Accounts/{EXOTEL_SID}/Sms/send.json"
    async with httpx.AsyncClient() as client:
        response = await client.post(
            url,
            auth=(EXOTEL_API_KEY, EXOTEL_API_TOKEN),
            data={"From": EXOTEL_FROM, "To": to_number, "Body": message_body},
        )
        response.raise_for_status()
        sid = response.json().get("SMSMessage", {}).get("Sid", "")
        print(f"[SMS] Sent to {to_number} | SID: {sid}")
        return sid


async def send_sms_reminder(to_number: str, patient_name: str, doctor: str, date: str, time: str, token: int = 0):
    message_body = (
        f"வணக்கம் {patient_name}!\n"
        f"Reminder: Appointment tomorrow.\n"
        f"Token No: {token} | Doctor: {doctor}\n"
        f"Date: {date} at {time}"
    )
    url = f"https://api.exotel.com/v1/Accounts/{EXOTEL_SID}/Sms/send.json"
    async with httpx.AsyncClient() as client:
        response = await client.post(
            url,
            auth=(EXOTEL_API_KEY, EXOTEL_API_TOKEN),
            data={"From": EXOTEL_FROM, "To": to_number, "Body": message_body},
        )
        response.raise_for_status()
        print(f"[SMS Reminder] Sent to {to_number}")
