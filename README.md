# Skandha Clinic — AI Voice Receptionist (Kavitha)
**Tamil-first voice agent for Dr. Mohanasundaram's clinic, Anna Nagar West, Chennai**

---

## Stack
| Layer | Service | Why |
|-------|---------|-----|
| Telephony | Twilio | Indian +91 numbers, easy setup, great docs |
| STT | Sarvam Saarika v2.5 | Native Tamil, handles Tanglish |
| LLM | Claude Sonnet 4 | Best reasoning for Tamil conversations |
| TTS | Sarvam Bulbul v3 (priya) | Most natural Tamil female voice |
| Framework | Pipecat | Open-source, handles real-time audio pipeline |

---

## Setup

### 1. Install dependencies
```bash
pip install "pipecat-ai[sarvam,anthropic,silero]" fastapi uvicorn python-dotenv httpx
```

### 2. Create .env file
```env
SARVAM_API_KEY=          # get from dashboard.sarvam.ai (free tier available)
ANTHROPIC_API_KEY=       # get from console.anthropic.com
TWILIO_ACCOUNT_SID=      # get from console.twilio.com → Account Info
TWILIO_AUTH_TOKEN=       # get from console.twilio.com → Account Info
TWILIO_PHONE_NUMBER=     # your Twilio India number e.g. +914466XXXXXX
AGENT_WS_URL=wss://your-domain.com:8765
```

### 3. Get your API keys
- **Sarvam AI**: https://dashboard.sarvam.ai — sign up free, ₹1,000 free credits
- **Anthropic**: https://console.anthropic.com
- **Twilio**: https://console.twilio.com — buy an Indian number under Phone Numbers → Manage → Buy a number (search country: India)

### 4. Run locally for testing
```bash
# Terminal 1 — start the voice agent
python agent.py

# Terminal 2 — start the telephony bridge
uvicorn telephony_bridge:app --host 0.0.0.0 --port 8000

# Terminal 3 — expose to internet (for Exotel webhook)
ngrok http 8000
```

### 5. Configure Twilio
1. Log in to console.twilio.com
2. Go to Phone Numbers → Manage → Active Numbers → click your number
3. Under "Voice Configuration" → set Webhook URL to: `https://your-ngrok-url.ngrok.io/call/incoming`
4. Set the status callback URL to: `https://your-ngrok-url.ngrok.io/call/status`
5. Save and call the number — Kavitha answers in Tamil!

---

## Voice: Kavitha (Sarvam Bulbul v3 — 'priya')
- Language: Tamil (ta-IN)
- Code-mixing: Handles Tanglish naturally (e.g., "appointment fix பண்ணலாம்")
- Pace: 0.95× (slightly slower for phone clarity)

To test different Tamil voices, change `voice_id` in `agent.py`:
- `"priya"` — warm, conversational (recommended ✓)
- `"ishita"` — bright, friendly
- `"ratan"` — male voice (if you prefer a male receptionist)

---

## What Kavitha can do
- ✅ Greet in Tamil, switch to English if needed
- ✅ Book appointments (Dr. Mohanasundaram or Dr. Vasanthi)
- ✅ Check availability by day and time
- ✅ Take messages for the doctor
- ✅ Give clinic address and directions
- ✅ Handle emergency routing (108 + clinic number)
- ✅ Send SMS confirmation after booking

## What comes next
- [ ] Connect Google Calendar for real-time availability
- [ ] WhatsApp Business notification to clinic on each booking
- [ ] Call recording + transcript in a simple dashboard
- [ ] Add more doctors as clinic grows
- [ ] Multi-language: Tamil + English + Hindi

---

## Costs (estimate for ~200 calls/month)
| Service | Cost |
|---------|------|
| Sarvam STT + TTS | ~₹300–500/month |
| Claude API | ~₹400–600/month |
| Twilio calls + SMS | ~₹1,000–2,000/month |
| **Total** | **~₹1,700–3,100/month** |

Versus hiring a receptionist: ₹12,000–18,000/month. ROI is immediate.
