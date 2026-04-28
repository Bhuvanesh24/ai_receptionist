"""
Doctor dashboard — HTML pages using Jinja2 templates.
Session-cookie auth (separate from the API JWT).
"""

import json
from datetime import date as date_cls
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from auth import verify_password, create_access_token
from database import get_db
from models import Appointment, Clinic, Doctor, User

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
templates = Jinja2Templates(directory="templates")

COOKIE_NAME = "clinic_session"

VOICES = [
    {"id": "priya", "label": "Priya (Female, Tamil, Warm)"},
    {"id": "ishita", "label": "Ishita (Female, Hindi accent)"},
    {"id": "ratan", "label": "Ratan (Male, Calm)"},
    {"id": "arjun", "label": "Arjun (Male, Energetic)"},
    {"id": "amol", "label": "Amol (Male, Professional)"},
    {"id": "maitreyi", "label": "Maitreyi (Female, Formal)"},
    {"id": "diya", "label": "Diya (Female, Friendly)"},
]


def _get_session_user(request: Request, db: Session) -> Optional[User]:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    try:
        from jose import jwt, JWTError
        import os
        payload = jwt.decode(token, os.getenv("JWT_SECRET", "change-me-in-production-please"), algorithms=["HS256"])
        user_id = int(payload.get("sub"))
        return db.query(User).filter_by(id=user_id).first()
    except Exception:
        return None


def _require_user(request: Request, db: Session) -> User:
    user = _get_session_user(request, db)
    if not user:
        raise HTTPException(status_code=302, headers={"Location": "/dashboard/login"})
    return user


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter_by(email=email).first()
    if not user or not verify_password(password, user.hashed_password):
        return templates.TemplateResponse("login.html", {"request": request, "error": "Invalid email or password."})
    token = create_access_token({"sub": str(user.id), "clinic_id": user.clinic_id})
    response = RedirectResponse(url="/dashboard/home", status_code=302)
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax")
    return response


@router.get("/logout")
def logout():
    response = RedirectResponse(url="/dashboard/login", status_code=302)
    response.delete_cookie(COOKIE_NAME)
    return response


@router.get("/home", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)

    clinic = db.query(Clinic).filter_by(id=user.clinic_id).first()
    today = date_cls.today().isoformat()
    appointments = (
        db.query(Appointment)
        .filter_by(clinic_id=user.clinic_id, date=today)
        .order_by(Appointment.token_number)
        .all()
    )
    appt_list = [
        {
            "id": a.id,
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
    return templates.TemplateResponse("home.html", {
        "request": request,
        "clinic_name": clinic.name,
        "today": today,
        "appointments": appt_list,
    })


@router.get("/appointments", response_class=HTMLResponse)
def appointments_page(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)

    clinic = db.query(Clinic).filter_by(id=user.clinic_id).first()
    q = db.query(Appointment).filter_by(clinic_id=user.clinic_id)
    if status:
        q = q.filter_by(status=status)
    if date_from:
        q = q.filter(Appointment.date >= date_from)
    if date_to:
        q = q.filter(Appointment.date <= date_to)
    appointments = q.order_by(Appointment.date, Appointment.token_number).all()
    appt_list = [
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
    return templates.TemplateResponse("appointments.html", {
        "request": request,
        "clinic_name": clinic.name,
        "appointments": appt_list,
        "date_from": date_from,
        "date_to": date_to,
        "status": status,
    })


@router.post("/appointments/{appointment_id}/cancel")
def cancel_appointment(appointment_id: int, request: Request, db: Session = Depends(get_db)):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)
    appt = db.query(Appointment).filter_by(id=appointment_id, clinic_id=user.clinic_id).first()
    if appt:
        appt.status = "cancelled"
        db.commit()
    return RedirectResponse(url="/dashboard/appointments", status_code=302)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)
    clinic = db.query(Clinic).filter_by(id=user.clinic_id).first()
    return templates.TemplateResponse("settings.html", {
        "request": request,
        "clinic_name": clinic.name,
        "current_voice": clinic.voice_id,
        "current_pace": clinic.voice_pace,
        "open_time": clinic.open_time,
        "close_time": clinic.close_time,
        "lunch_start": clinic.lunch_start,
        "lunch_end": clinic.lunch_end,
        "voices": VOICES,
    })


@router.post("/settings/voice")
def update_voice(
    request: Request,
    voice_id: str = Form(...),
    voice_pace: float = Form(...),
    db: Session = Depends(get_db),
):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)
    clinic = db.query(Clinic).filter_by(id=user.clinic_id).first()
    valid_voices = {v["id"] for v in VOICES}
    if voice_id not in valid_voices:
        return templates.TemplateResponse("settings.html", {
            "request": request, "clinic_name": clinic.name,
            "current_voice": clinic.voice_id, "current_pace": clinic.voice_pace,
            "open_time": clinic.open_time, "close_time": clinic.close_time,
            "lunch_start": clinic.lunch_start, "lunch_end": clinic.lunch_end,
            "voices": VOICES, "error": "Invalid voice selection.",
        })
    clinic.voice_id = voice_id
    clinic.voice_pace = max(0.5, min(2.0, voice_pace))
    db.commit()
    return templates.TemplateResponse("settings.html", {
        "request": request, "clinic_name": clinic.name,
        "current_voice": clinic.voice_id, "current_pace": clinic.voice_pace,
        "open_time": clinic.open_time, "close_time": clinic.close_time,
        "lunch_start": clinic.lunch_start, "lunch_end": clinic.lunch_end,
        "voices": VOICES, "success": "Voice settings saved.",
    })


@router.post("/settings/hours")
def update_hours(
    request: Request,
    open_time: str = Form(...),
    close_time: str = Form(...),
    lunch_start: str = Form(...),
    lunch_end: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _get_session_user(request, db)
    if not user:
        return RedirectResponse(url="/dashboard/login", status_code=302)
    clinic = db.query(Clinic).filter_by(id=user.clinic_id).first()
    clinic.open_time = open_time
    clinic.close_time = close_time
    clinic.lunch_start = lunch_start
    clinic.lunch_end = lunch_end
    db.commit()
    return templates.TemplateResponse("settings.html", {
        "request": request, "clinic_name": clinic.name,
        "current_voice": clinic.voice_id, "current_pace": clinic.voice_pace,
        "open_time": clinic.open_time, "close_time": clinic.close_time,
        "lunch_start": clinic.lunch_start, "lunch_end": clinic.lunch_end,
        "voices": VOICES, "success": "Clinic hours saved.",
    })
