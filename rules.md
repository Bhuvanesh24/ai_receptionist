Working days : Monday - Saturday
Working hours : 9:30 AM - 10:00 PM
Lunch time : 1:00 PM - 2:00 PM
Two doctors : Dr. Bala(General Practitioner) , Dr. Naveen (Dermatologist) 
Dr. Bala is available on Monday, Wednesday, Friday, Saturday
Dr. Naveen is available on Tuesday, Thursday, Saturday

Special days : Sunday , 2nd & 4th Saturday (Holiday) and other public holidays (Holiday)

Appointment slots : 10 minutes
Follow-up : 20 minutes
Follow-up for Skin specialist : 30 minutes


Induce Token system have a table for each day , start with token no 1 and move on for each appointment.
Provide the token number to the patient on call and also send an sms.
Ask which doctor want to see and based on that move the call forward.

Follow these rules strictly and be a good conversational agent. Avoid unnecessary questions and get to the point quickly. And we have to follow an appointment table each day , in which we have to enter the details of the patient and the token number and the doctor name and the appointment time and the follow-up time and the token number. 

We should follow this as the main token based system and then after a successfull appointment booking we should send an sms to the patient with the token number and the appointment time and the doctor name and the follow-up time and the token number. same goes for the doctor also

## VOICE CONSISTENCY (CRITICAL)
- The voice and tone selected by the clinic is loaded ONCE when the call starts.
- The SAME voice (Sarvam TTS voice_id) must be used for the ENTIRE call — no switching mid-call.
- This is enforced at the architecture level: SarvamTTSService is instantiated once per call pipeline with the clinic's stored voice_id.
- Clinics can change their voice from the dashboard, but the change takes effect on the next call, not the current one.

## INTENT DETECTION (NO IVR KEYPAD)
- The voice agent must listen to the caller's natural speech and infer their intent.
- Do NOT ask the caller to "press 1 for appointment, press 2 for cancellation".
- Infer intent from the caller's words:
    - "appointment வேணும்" / "booking பண்ணணும்" → book_appointment flow
    - "cancel பண்ணணும்" / "appointment வேண்டாம்" → cancel_appointment flow
    - "doctor இருக்காரா?" / "clinic open ஆ?" → check_current_status tool
    - "நாளைக்கு appointment இருக்கா?" → check_availability tool
    - "என் token number என்ன?" / "எத்தனை token?" → get_token_status tool
    - Cannot book immediately → take_message flow
- The LLM decides which tool to call based on inferred intent from natural speech.

## CONCURRENT CALLS
- Each incoming call spawns an independent Pipecat pipeline with its own STT/LLM/TTS instances.
- Calls from different clinics are fully isolated — no shared state between calls.
- Token counters and appointment records are persisted in SQLite DB (not in-memory), so they survive server restarts.
- The token counter for each doctor continues from where it left off across restarts.

## MULTI-CLINIC PLATFORM RULES
- Each clinic is identified by its Exotel phone number in the database.
- The system prompt, voice, doctor availability, and hours are all loaded dynamically per clinic per call.
- Token numbers are scoped per clinic + doctor + date — different clinics have independent token sequences.
- The doctor dashboard (/dashboard) allows clinic admins to view today's tokens, manage appointments, and update voice settings.
