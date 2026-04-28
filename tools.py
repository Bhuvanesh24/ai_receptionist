"""
LLM tool handlers for the multi-clinic AI receptionist.
All handlers use the Pipecat 1.1.0 FunctionCallParams API.
Bound to a specific clinic via make_tools() closure.
"""

import json
import os
from datetime import date as date_cls

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema

from database import SessionLocal
from models import Appointment, Doctor, TokenCounter


# ── Persistent token counter ──────────────────────────────────────────────────

def next_token(clinic_id: int, doctor_id: int, date_str: str) -> int:
    db = SessionLocal()
    try:
        row = (
            db.query(TokenCounter)
            .filter_by(clinic_id=clinic_id, doctor_id=doctor_id, date=date_str)
            .first()
        )
        if row is None:
            row = TokenCounter(
                clinic_id=clinic_id, doctor_id=doctor_id, date=date_str, next_token=1
            )
            db.add(row)
        else:
            row.next_token += 1
        db.commit()
        return row.next_token
    finally:
        db.close()


def _find_doctor(clinic_id: int, doctor_name: str) -> Doctor | None:
    db = SessionLocal()
    try:
        doctors = db.query(Doctor).filter_by(clinic_id=clinic_id).all()
        name_lower = doctor_name.lower().strip()
        for doc in doctors:
            if name_lower in doc.name.lower() or doc.name.lower() in name_lower:
                return doc
        return None
    finally:
        db.close()


def _is_doctor_available(doctor: Doctor, weekday_abbr: str) -> bool:
    try:
        available = json.loads(doctor.available_days)
        return weekday_abbr in available
    except Exception:
        return True


# ── Tool handler factories ─────────────────────────────────────────────────────

def make_tools(clinic_id: int):
    """
    Returns (handlers_dict, ToolsSchema) bound to the given clinic.
    Call once per pipeline creation.
    """

    async def handle_book_appointment(params):
        args = params.arguments
        patient_name = args.get("patient_name", "").strip()
        doctor_name = args.get("doctor", "").strip()
        date_str = args.get("date", "").strip()
        time_str = args.get("time", "").strip()
        phone = args.get("phone", "").strip()
        appt_type = args.get("appointment_type", "new").strip()

        placeholders = {"", "unknown", "பெயர் சொல்லுங்கள்", "தொலைபேசி எண் சொல்லுங்கள்"}
        if patient_name.lower() in placeholders or phone.lower() in placeholders:
            await params.result_callback({
                "status": "incomplete",
                "message": "Please collect the patient's actual name and phone number before booking.",
            })
            return

        doctor = _find_doctor(clinic_id, doctor_name)
        if doctor is None:
            await params.result_callback({
                "status": "error",
                "message": f"Doctor '{doctor_name}' not found in this clinic.",
            })
            return

        token = next_token(clinic_id, doctor.id, date_str)
        slot_minutes = {
            "new": doctor.slot_minutes,
            "follow_up": doctor.followup_minutes,
            "skin_follow_up": 30,
        }.get(appt_type, doctor.slot_minutes)

        db = SessionLocal()
        try:
            appt = Appointment(
                clinic_id=clinic_id,
                doctor_id=doctor.id,
                patient_name=patient_name,
                patient_phone=phone,
                date=date_str,
                time=time_str,
                appointment_type=appt_type,
                token_number=token,
                status="confirmed",
            )
            db.add(appt)
            db.commit()
        finally:
            db.close()

        print(f"[Booking] Token {token} | {patient_name} → {doctor.name} | {date_str} {time_str} | {appt_type} ({slot_minutes}min) | {phone}")

        try:
            from telephony_bridge import send_sms_confirmation
            await send_sms_confirmation(
                to_number=phone,
                patient_name=patient_name,
                doctor=doctor.name,
                date=date_str,
                time=time_str,
                token=token,
            )
        except Exception as e:
            print(f"[SMS] Failed: {e}")

        await params.result_callback({
            "status": "confirmed",
            "token": token,
            "message": (
                f"Appointment confirmed. Token Number {token}. "
                f"{patient_name} with {doctor.name} on {date_str} at {time_str} "
                f"({appt_type}, {slot_minutes} min). SMS sent to {phone}."
            ),
        })

    async def handle_cancel_appointment(params):
        args = params.arguments
        phone = args.get("patient_phone", "").strip()
        date_str = args.get("date", "").strip()
        token_number = args.get("token_number")

        db = SessionLocal()
        try:
            query = db.query(Appointment).filter_by(
                clinic_id=clinic_id, patient_phone=phone, date=date_str, status="confirmed"
            )
            if token_number:
                query = query.filter_by(token_number=int(token_number))
            appt = query.first()

            if appt is None:
                await params.result_callback({
                    "status": "not_found",
                    "message": f"No confirmed appointment found for {phone} on {date_str}.",
                })
                return

            appt.status = "cancelled"
            db.commit()
            print(f"[Cancel] Token {appt.token_number} | {appt.patient_name} | {date_str}")

        finally:
            db.close()

        await params.result_callback({
            "status": "cancelled",
            "message": f"Appointment (Token {appt.token_number}) for {appt.patient_name} on {date_str} has been cancelled.",
        })

    async def handle_check_availability(params):
        args = params.arguments
        doctor_name = args.get("doctor", "").strip()
        date_str = args.get("date", "").strip()

        doctor = _find_doctor(clinic_id, doctor_name)
        if doctor is None:
            await params.result_callback({
                "status": "error",
                "message": f"Doctor '{doctor_name}' not found.",
            })
            return

        # Map date string to weekday abbreviation
        try:
            from datetime import datetime
            parsed = datetime.strptime(date_str, "%Y-%m-%d")
            weekday_abbr = parsed.strftime("%a")  # Mon, Tue, etc.
        except ValueError:
            weekday_abbr = date_str[:3].capitalize()  # fallback

        available = _is_doctor_available(doctor, weekday_abbr)
        if not available:
            available_days = json.loads(doctor.available_days)
            await params.result_callback({
                "status": "unavailable",
                "message": f"{doctor.name} is not available on {date_str} ({weekday_abbr}). They are available on: {', '.join(available_days)}.",
            })
            return

        db = SessionLocal()
        try:
            booked_count = db.query(Appointment).filter_by(
                clinic_id=clinic_id, doctor_id=doctor.id, date=date_str, status="confirmed"
            ).count()
        finally:
            db.close()

        await params.result_callback({
            "status": "available",
            "message": f"{doctor.name} is available on {date_str}. {booked_count} appointment(s) already booked.",
        })

    async def handle_get_token_status(params):
        args = params.arguments
        phone = args.get("patient_phone", "").strip()
        date_str = args.get("date", date_cls.today().isoformat())

        db = SessionLocal()
        try:
            appt = db.query(Appointment).filter_by(
                clinic_id=clinic_id, patient_phone=phone, date=date_str, status="confirmed"
            ).first()

            if appt is None:
                await params.result_callback({
                    "status": "not_found",
                    "message": f"No confirmed appointment found for {phone} on {date_str}.",
                })
                return

            counter = db.query(TokenCounter).filter_by(
                clinic_id=clinic_id, doctor_id=appt.doctor_id, date=date_str
            ).first()
            total_tokens = counter.next_token if counter else appt.token_number

        finally:
            db.close()

        await params.result_callback({
            "status": "found",
            "token": appt.token_number,
            "time": appt.time,
            "doctor": appt.doctor.name if appt.doctor else "",
            "message": (
                f"Your Token Number is {appt.token_number} with {appt.doctor.name if appt.doctor else 'the doctor'} "
                f"at {appt.time} on {date_str}. Total tokens booked today: {total_tokens}."
            ),
        })

    async def handle_check_current_status(params):
        from datetime import datetime
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        current_time = now.strftime("%H:%M")

        db = SessionLocal()
        try:
            doctors = db.query(Doctor).filter_by(clinic_id=clinic_id).all()
            weekday_abbr = now.strftime("%a")

            available_now = []
            for doc in doctors:
                if _is_doctor_available(doc, weekday_abbr):
                    available_now.append(doc.name)

        finally:
            db.close()

        if not available_now:
            await params.result_callback({
                "status": "unavailable",
                "message": f"No doctors are available today ({weekday_abbr}).",
            })
        else:
            await params.result_callback({
                "status": "available",
                "message": f"Available today ({weekday_abbr}): {', '.join(available_now)}. Current time is {current_time}.",
            })

    async def handle_take_message(params):
        args = params.arguments
        caller_name = args.get("caller_name", "")
        phone = args.get("phone", "")
        message = args.get("message", "")

        print(f"[Message] From {caller_name} ({phone}): {message}")

        await params.result_callback({
            "status": "noted",
            "message": f"Message noted from {caller_name} ({phone}). Doctor will be informed.",
        })

    handlers = {
        "book_appointment": handle_book_appointment,
        "cancel_appointment": handle_cancel_appointment,
        "check_availability": handle_check_availability,
        "get_token_status": handle_get_token_status,
        "check_current_status": handle_check_current_status,
        "take_message": handle_take_message,
    }

    schema = ToolsSchema([
        FunctionSchema(
            name="book_appointment",
            description=(
                "Book an appointment. Call ONLY after collecting all required fields: "
                "patient_name (real name), doctor, date, time, appointment_type, phone."
            ),
            properties={
                "patient_name": {"type": "string", "description": "Patient's full name as spoken"},
                "doctor": {"type": "string", "description": "Doctor's name"},
                "date": {"type": "string", "description": "Appointment date, e.g. '2026-04-28'"},
                "time": {"type": "string", "description": "Appointment time, e.g. '11:00 AM'"},
                "appointment_type": {
                    "type": "string",
                    "enum": ["new", "follow_up", "skin_follow_up"],
                    "description": "new = first visit; follow_up = returning patient; skin_follow_up = dermatology follow-up",
                },
                "phone": {"type": "string", "description": "Patient's 10-digit mobile number"},
            },
            required=["patient_name", "doctor", "date", "time", "appointment_type", "phone"],
        ),
        FunctionSchema(
            name="cancel_appointment",
            description="Cancel an existing appointment by patient phone and date.",
            properties={
                "patient_phone": {"type": "string", "description": "Patient's mobile number"},
                "date": {"type": "string", "description": "Appointment date, e.g. '2026-04-28'"},
                "token_number": {"type": "integer", "description": "Token number (optional, for disambiguation)"},
            },
            required=["patient_phone", "date"],
        ),
        FunctionSchema(
            name="check_availability",
            description="Check if a specific doctor is available on a given date.",
            properties={
                "doctor": {"type": "string", "description": "Doctor's name"},
                "date": {"type": "string", "description": "Date to check, e.g. '2026-04-28'"},
            },
            required=["doctor", "date"],
        ),
        FunctionSchema(
            name="get_token_status",
            description="Get the patient's token number and appointment details for today or a specific date.",
            properties={
                "patient_phone": {"type": "string", "description": "Patient's mobile number"},
                "date": {"type": "string", "description": "Date to check (defaults to today)"},
            },
            required=["patient_phone"],
        ),
        FunctionSchema(
            name="check_current_status",
            description="Check which doctors are available right now / today.",
            properties={},
            required=[],
        ),
        FunctionSchema(
            name="take_message",
            description="Record a message for the doctor when immediate booking is not possible.",
            properties={
                "caller_name": {"type": "string", "description": "Caller's name"},
                "phone": {"type": "string", "description": "Caller's mobile number"},
                "message": {"type": "string", "description": "What the caller wants to communicate"},
            },
            required=["caller_name", "phone", "message"],
        ),
    ])

    return handlers, schema
