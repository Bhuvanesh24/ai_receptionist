"""
APScheduler — daily reminder SMS sent at 9 AM for next-day appointments.
Integrated into the telephony_bridge FastAPI app on startup.
"""

from datetime import date, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from database import SessionLocal
from models import Appointment


scheduler = AsyncIOScheduler()


@scheduler.scheduled_job("cron", hour=9, minute=0)
async def send_daily_reminders():
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    db = SessionLocal()
    try:
        appointments = (
            db.query(Appointment)
            .filter_by(date=tomorrow, status="confirmed")
            .all()
        )
        print(f"[Scheduler] Sending reminders for {len(appointments)} appointments on {tomorrow}")

        from telephony_bridge import send_sms_reminder
        for appt in appointments:
            try:
                await send_sms_reminder(
                    to_number=appt.patient_phone,
                    patient_name=appt.patient_name,
                    doctor=appt.doctor.name if appt.doctor else "",
                    date=appt.date,
                    time=appt.time,
                    token=appt.token_number,
                )
            except Exception as e:
                print(f"[Scheduler] SMS failed for {appt.patient_phone}: {e}")
    finally:
        db.close()


def start_scheduler():
    scheduler.start()
    print("[Scheduler] Reminder scheduler started (daily at 9:00 AM).")
