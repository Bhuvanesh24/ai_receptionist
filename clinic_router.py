"""
REST API for clinic self-service: registration, login, config management.
Mount on the main FastAPI app with prefix /api/clinic.
"""

import json
from datetime import date as date_cls
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth import create_access_token, get_current_user, hash_password, verify_password
from database import get_db
from models import Appointment, Clinic, Doctor, TokenCounter, User

router = APIRouter(prefix="/api/clinic", tags=["clinic"])


# ── Request / Response models ─────────────────────────────────────────────────

class DoctorIn(BaseModel):
    name: str
    specialty: str = "General Practitioner"
    available_days: List[str] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    slot_minutes: int = 10
    followup_minutes: int = 20


class ClinicRegisterIn(BaseModel):
    name: str
    phone_number: str
    specialty: str = ""
    working_days: List[str] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    open_time: str = "09:30"
    close_time: str = "22:00"
    lunch_start: str = "13:00"
    lunch_end: str = "14:00"
    voice_id: str = "priya"
    voice_pace: float = 0.95
    admin_email: str
    admin_password: str
    doctors: List[DoctorIn] = []


class VoiceUpdateIn(BaseModel):
    voice_id: str
    voice_pace: Optional[float] = None


class ClinicConfigOut(BaseModel):
    id: int
    name: str
    phone_number: str
    specialty: str
    working_days: List[str]
    open_time: str
    close_time: str
    lunch_start: str
    lunch_end: str
    voice_id: str
    voice_pace: float


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/register", status_code=201)
def register_clinic(body: ClinicRegisterIn, db: Session = Depends(get_db)):
    if db.query(Clinic).filter_by(phone_number=body.phone_number).first():
        raise HTTPException(status_code=400, detail="Phone number already registered.")
    if db.query(User).filter_by(email=body.admin_email).first():
        raise HTTPException(status_code=400, detail="Email already in use.")

    clinic = Clinic(
        name=body.name,
        phone_number=body.phone_number,
        specialty=body.specialty,
        working_days=json.dumps(body.working_days),
        open_time=body.open_time,
        close_time=body.close_time,
        lunch_start=body.lunch_start,
        lunch_end=body.lunch_end,
        voice_id=body.voice_id,
        voice_pace=body.voice_pace,
    )
    db.add(clinic)
    db.flush()

    for doc in body.doctors:
        db.add(Doctor(
            clinic_id=clinic.id,
            name=doc.name,
            specialty=doc.specialty,
            available_days=json.dumps(doc.available_days),
            slot_minutes=doc.slot_minutes,
            followup_minutes=doc.followup_minutes,
        ))

    user = User(
        clinic_id=clinic.id,
        email=body.admin_email,
        hashed_password=hash_password(body.admin_password),
        role="admin",
    )
    db.add(user)
    db.commit()

    return {"clinic_id": clinic.id, "message": "Clinic registered successfully."}


@router.post("/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=form.username).first()
    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = create_access_token({"sub": str(user.id), "clinic_id": user.clinic_id})
    return {"access_token": token, "token_type": "bearer"}


@router.get("/config", response_model=ClinicConfigOut)
def get_config(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    clinic = db.query(Clinic).filter_by(id=current_user.clinic_id).first()
    if not clinic:
        raise HTTPException(status_code=404, detail="Clinic not found.")
    return ClinicConfigOut(
        id=clinic.id,
        name=clinic.name,
        phone_number=clinic.phone_number,
        specialty=clinic.specialty,
        working_days=json.loads(clinic.working_days),
        open_time=clinic.open_time,
        close_time=clinic.close_time,
        lunch_start=clinic.lunch_start,
        lunch_end=clinic.lunch_end,
        voice_id=clinic.voice_id,
        voice_pace=clinic.voice_pace,
    )


@router.patch("/voice")
def update_voice(
    body: VoiceUpdateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    valid_voices = {"priya", "ishita", "ratan", "arjun", "amol", "maitreyi", "diya"}
    if body.voice_id not in valid_voices:
        raise HTTPException(status_code=400, detail=f"Invalid voice_id. Choose from: {valid_voices}")

    clinic = db.query(Clinic).filter_by(id=current_user.clinic_id).first()
    clinic.voice_id = body.voice_id
    if body.voice_pace is not None:
        clinic.voice_pace = max(0.5, min(2.0, body.voice_pace))
    db.commit()
    return {"message": "Voice updated.", "voice_id": clinic.voice_id, "voice_pace": clinic.voice_pace}


@router.get("/tokens/{date_str}")
def get_tokens_for_date(
    date_str: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    appointments = (
        db.query(Appointment)
        .filter_by(clinic_id=current_user.clinic_id, date=date_str)
        .order_by(Appointment.token_number)
        .all()
    )
    return [
        {
            "token": a.token_number,
            "patient": a.patient_name,
            "phone": a.patient_phone,
            "doctor": a.doctor.name if a.doctor else "",
            "time": a.time,
            "type": a.appointment_type,
            "status": a.status,
        }
        for a in appointments
    ]


@router.get("/appointments")
def list_appointments(
    status: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Appointment).filter_by(clinic_id=current_user.clinic_id)
    if status:
        q = q.filter_by(status=status)
    if date_from:
        q = q.filter(Appointment.date >= date_from)
    if date_to:
        q = q.filter(Appointment.date <= date_to)
    appointments = q.order_by(Appointment.date, Appointment.token_number).all()
    return [
        {
            "id": a.id,
            "token": a.token_number,
            "patient": a.patient_name,
            "phone": a.patient_phone,
            "doctor": a.doctor.name if a.doctor else "",
            "date": a.date,
            "time": a.time,
            "type": a.appointment_type,
            "status": a.status,
        }
        for a in appointments
    ]


@router.patch("/appointments/{appointment_id}/cancel")
def cancel_appointment_api(
    appointment_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    appt = db.query(Appointment).filter_by(id=appointment_id, clinic_id=current_user.clinic_id).first()
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found.")
    appt.status = "cancelled"
    db.commit()
    return {"message": "Appointment cancelled."}
