# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Multi-clinic Tamil-first AI voice receptionist SaaS platform. Any clinic can register, configure doctors/hours/voice, and get a dedicated Tamil AI receptionist. Handles inbound calls via Exotel, transcribes Tamil speech with Sarvam STT, reasons with Groq/Llama, and responds with Sarvam TTS.

## Running the Project

Single process — the bridge handles all routing per call:

```bash
# Start the telephony bridge (also initialises DB on startup)
uvicorn telephony_bridge:app --host 0.0.0.0 --port 8000

# Expose to Exotel via ngrok
ngrok http 8000
# Paste the ngrok HTTPS URL into Exotel AppLet webhook: https://<ngrok>/call/incoming
```

Standalone single-clinic test (no Exotel needed):
```bash
python agent.py   # starts WebSocket server on port 8765
```

## Environment Variables

Create a `.env` file:
```
SARVAM_API_KEY=          # dashboard.sarvam.ai
GROQ_API_KEY=            # console.groq.com
EXOTEL_API_KEY=
EXOTEL_API_TOKEN=
EXOTEL_ACCOUNT_SID=
EXOTEL_PHONE_NUMBER=     # e.g., 09XXXXXXXXX
AGENT_WS_BASE_URL=       # wss://your-ngrok-domain.com  (no trailing slash, no path)
JWT_SECRET=              # any random secret for dashboard auth
```

## Installing Dependencies

```bash
pip install "pipecat-ai[sarvam,silero,openai]" fastapi uvicorn python-dotenv httpx \
            sqlalchemy python-jose[cryptography] passlib apscheduler jinja2 websockets
```

## Architecture

**Call flow:**
1. Exotel receives inbound call → POSTs to `telephony_bridge.py:/call/incoming`
2. Bridge identifies clinic by called phone number (DB lookup on `Clinic.phone_number`)
3. Bridge returns ExoML `<Connect><Stream url="/ws/{clinic_id}/{call_sid}">` to Exotel
4. Exotel opens WebSocket → bridge's `/ws/{clinic_id}/{call_sid}` endpoint
5. Bridge spawns a per-call Pipecat pipeline on an ephemeral port, proxies WS to it
6. Each pipeline: VAD → Sarvam STT → Groq LLM → Sarvam TTS — fully isolated per call
7. Voice/pace loaded from DB at call start — same voice for entire call, no mid-call switching

**Concurrent calls:** each call is a separate asyncio task + ephemeral pipeline. No shared in-memory state.

## Key Files

| File | Role |
|------|------|
| `agent.py` | Pipecat pipeline — `run_pipeline()` (standalone) and `run_pipeline_ws()` (bridge mode) |
| `telephony_bridge.py` | FastAPI app — Exotel webhook, per-call WS, SMS helpers, mounts clinic/admin routers |
| `models.py` | SQLAlchemy ORM: Clinic, Doctor, Appointment, TokenCounter, User |
| `database.py` | SQLite engine, `SessionLocal`, `init_db()`, `get_db()` |
| `tools.py` | `make_tools(clinic_id)` — all LLM tool handlers with persistent DB writes |
| `system_prompt.py` | `generate_system_prompt(clinic_config)` — dynamic per-clinic prompt |
| `auth.py` | JWT auth (`python-jose`), password hashing (`passlib` pbkdf2_sha256) |
| `clinic_router.py` | REST API: `/api/clinic/register`, `/login`, `/config`, `/voice`, `/tokens`, `/appointments` |
| `admin_router.py` | Doctor dashboard Jinja2 HTML pages at `/dashboard/*` |
| `scheduler.py` | APScheduler cron — daily 9 AM reminder SMS for next-day appointments |
| `rules.md` | Behavioural rules for the LLM agent |
| `templates/` | Jinja2 HTML templates for the dashboard |

## Database

SQLite file `clinic.db` is created automatically on startup. Tables: `clinics`, `doctors`, `appointments`, `token_counters`, `users`.

Token numbers are persistent across restarts: `TokenCounter` table holds `next_token` per `(clinic_id, doctor_id, date)`.

## Doctor Dashboard

- Login: `http://localhost:8000/dashboard/login`
- Home: today's token queue, live-refreshes every 30s
- Appointments: full list with cancel action
- Settings: voice picker (priya/ishita/ratan/arjun/amol/maitreyi/diya), pace slider, clinic hours

## API Quick Reference

```bash
# Register clinic
POST /api/clinic/register  body: {name, phone_number, admin_email, admin_password, doctors:[...]}

# Login
POST /api/clinic/login  form: username=<email>&password=<pass>  → {access_token}

# Config (auth required)
GET  /api/clinic/config
PATCH /api/clinic/voice  body: {voice_id, voice_pace}
GET  /api/clinic/tokens/{date}        # e.g. 2026-04-28
GET  /api/clinic/appointments
PATCH /api/clinic/appointments/{id}/cancel
```

## Behavioural Rules (rules.md)

- Start in Tamil; switch to English only if caller speaks English
- Short conversational responses — no long paragraphs
- No medical advice, diagnoses, or medication confirmation
- Route emergencies to ambulance 108
- Intent detection from natural speech (no IVR keypad — never ask to "press 1")
- Same voice (Sarvam TTS voice_id) for entire call — change takes effect on next call
- Token system: persistent per doctor per day, survives restarts
