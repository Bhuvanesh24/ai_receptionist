"""
Twilio Telephony Bridge for Skandha Clinic
-------------------------------------------------
Replaces Exotel. Twilio provides Indian numbers (+91) and
streams call audio via WebSocket to the Pipecat voice agent.

Install:
  pip install fastapi uvicorn twilio httpx python-dotenv

Environment variables (.env):
  TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxx
  TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxx
  TWILIO_PHONE_NUMBER=+914466XXXXXX   ← your Twilio India number
  AGENT_WS_URL=wss://your-domain.com:8765

Run:
  uvicorn telephony_bridge:app --host 0.0.0.0 --port 8000
  ngrok http 8000  ← paste ngrok URL into Twilio Console webhook
"""

from fastapi import FastAPI, Request, Form
from fastapi.responses import PlainTextResponse
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Connect, Stream
import os
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()

TWILIO_SID   = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM  = os.getenv("TWILIO_PHONE_NUMBER")
AGENT_WS_URL = os.getenv("AGENT_WS_URL", "wss://your-domain.com:8765")

twilio_client = Client(TWILIO_SID, TWILIO_TOKEN)


@app.post("/call/incoming")
async def handle_incoming_call(
    request: Request,
    From: str = Form(default="Unknown"),
    CallSid: str = Form(default=""),
):
    """
    Twilio hits this webhook the moment a patient calls.
    We respond with TwiML that streams the call audio to our Pipecat agent.
    """
    print(f"[Incoming] Call from {From} | SID: {CallSid}")

    response = VoiceResponse()

    # <Connect><Stream> — sends real-time audio to our WebSocket agent
    connect = Connect()
    stream = Stream(url=AGENT_WS_URL)
    stream.parameter(name="caller_number", value=From)
    stream.parameter(name="call_sid", value=CallSid)
    stream.parameter(name="clinic", value="Skandha Clinic")
    connect.append(stream)
    response.append(connect)

    return PlainTextResponse(content=str(response), media_type="text/xml")


@app.post("/call/status")
async def call_status(
    CallSid: str = Form(default=""),
    CallStatus: str = Form(default=""),
    CallDuration: str = Form(default="0"),
    From: str = Form(default=""),
):
    """
    Twilio posts call lifecycle events here.
    Use this to log call analytics to your dashboard.
    """
    print(f"[Status] {CallSid} | {From} | {CallStatus} | {CallDuration}s")

    # TODO: Save to your database for the clinic dashboard
    # db.log_call(sid=CallSid, caller=From, status=CallStatus, duration=int(CallDuration))

    return PlainTextResponse("OK")


@app.get("/health")
async def health():
    return {"status": "Kavitha is ready", "clinic": "Skandha Clinic"}


# ── Send SMS confirmation after booking ──────────────────────────────────────

def send_sms_confirmation(to_number: str, patient_name: str, doctor: str, date: str, time: str):
    """
    Called from agent.py after a successful appointment booking.
    Sends Tamil + English confirmation SMS via Twilio.
    """
    message_body = (
        f"வணக்கம் {patient_name}!\n"
        f"Skandha Clinic appointment confirmed.\n"
        f"Doctor: {doctor}\n"
        f"Date: {date} at {time}\n"
        f"Address: 246A, 11th St, Anna Nagar West, Chennai.\n"
        f"Questions? Call 094865 15747."
    )

    message = twilio_client.messages.create(
        body=message_body,
        from_=TWILIO_FROM,
        to=to_number,
    )
    print(f"[SMS] Sent to {to_number} | SID: {message.sid}")
    return message.sid
