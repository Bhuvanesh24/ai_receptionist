from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from database import Base


class Clinic(Base):
    __tablename__ = "clinics"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    phone_number = Column(String, unique=True, nullable=False)  # Exotel number for routing
    specialty = Column(String, default="")
    working_days = Column(String, default='["Mon","Tue","Wed","Thu","Fri","Sat"]')  # JSON
    open_time = Column(String, default="09:30")
    close_time = Column(String, default="22:00")
    lunch_start = Column(String, default="13:00")
    lunch_end = Column(String, default="14:00")
    voice_id = Column(String, default="priya")   # Sarvam TTS voice
    voice_pace = Column(Float, default=0.95)
    created_at = Column(DateTime, default=datetime.utcnow)

    doctors = relationship("Doctor", back_populates="clinic", cascade="all, delete-orphan")
    appointments = relationship("Appointment", back_populates="clinic", cascade="all, delete-orphan")
    users = relationship("User", back_populates="clinic", cascade="all, delete-orphan")
    token_counters = relationship("TokenCounter", back_populates="clinic", cascade="all, delete-orphan")


class Doctor(Base):
    __tablename__ = "doctors"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    name = Column(String, nullable=False)
    specialty = Column(String, default="General Practitioner")
    available_days = Column(String, default='["Mon","Tue","Wed","Thu","Fri","Sat"]')  # JSON
    slot_minutes = Column(Integer, default=10)
    followup_minutes = Column(Integer, default=20)

    clinic = relationship("Clinic", back_populates="doctors")
    appointments = relationship("Appointment", back_populates="doctor", cascade="all, delete-orphan")
    token_counters = relationship("TokenCounter", back_populates="doctor", cascade="all, delete-orphan")


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    patient_name = Column(String, nullable=False)
    patient_phone = Column(String, nullable=False)
    date = Column(String, nullable=False)   # "2026-04-28"
    time = Column(String, nullable=False)   # "11:00"
    appointment_type = Column(String, default="new")  # new | follow_up | skin_follow_up
    token_number = Column(Integer, nullable=False)
    status = Column(String, default="confirmed")  # confirmed | cancelled | completed
    created_at = Column(DateTime, default=datetime.utcnow)

    clinic = relationship("Clinic", back_populates="appointments")
    doctor = relationship("Doctor", back_populates="appointments")


class TokenCounter(Base):
    __tablename__ = "token_counters"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    date = Column(String, nullable=False)   # "2026-04-28"
    next_token = Column(Integer, default=0)

    clinic = relationship("Clinic", back_populates="token_counters")
    doctor = relationship("Doctor", back_populates="token_counters")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    email = Column(String, unique=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(String, default="admin")  # admin | staff

    clinic = relationship("Clinic", back_populates="users")
