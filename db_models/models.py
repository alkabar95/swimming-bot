from datetime import datetime
from enum import Enum as PyEnum
from typing import Optional, List
from sqlalchemy import (
    Column, Integer, BigInteger, String, DateTime, Date, Time, Boolean, 
    ForeignKey, Enum as SQLEnum, Text, UniqueConstraint, Index
)
from sqlalchemy.orm import relationship, DeclarativeBase
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


class UserRole(PyEnum):
    TRAINER = "trainer"
    ASSISTANT = "assistant"
    STUDENT = "student"


class UserStatus(PyEnum):
    PENDING = "pending"
    ACTIVE = "active"
    REJECTED = "rejected"
    BLOCKED = "blocked"


class StudentType(PyEnum):
    CHILD = "child"
    ADULT = "adult"


class LessonStatus(PyEnum):
    SCHEDULED = "scheduled"
    DONE = "done"
    CANCELLED = "cancelled"


class AttendanceStatus(PyEnum):
    PRESENT = "present"
    ABSENT = "absent"
    NOT_MARKED = "not_marked"


class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    # nullable: manually-created accounts (added by trainer/assistant) have no
    # telegram_id until the person starts the bot. SQLite/PG allow many NULLs
    # in a UNIQUE column, so uniqueness still holds for real telegram ids.
    telegram_id = Column(BigInteger, unique=True, nullable=True, index=True)
    username = Column(String(255), nullable=True)
    first_name = Column(String(255), nullable=False)
    last_name = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)
    role = Column(SQLEnum(UserRole), nullable=False)
    status = Column(SQLEnum(UserStatus), default=UserStatus.PENDING, nullable=False)
    assigned_trainer_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    student_type = Column(SQLEnum(StudentType), nullable=True)
    birth_date = Column(Date, nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    confirmed_at = Column(DateTime, nullable=True)
    
    # Relationships
    assigned_trainer = relationship("User", remote_side=[id], backref="managed_users")
    tariffs = relationship("Tariff", back_populates="trainer")
    enrollments = relationship("Enrollment", back_populates="student")
    attendances = relationship("Attendance", foreign_keys="Attendance.student_id", back_populates="student")
    payments_marked = relationship("Payment", foreign_keys="Payment.marked_by_user_id", back_populates="marked_by")
    marked_attendances = relationship("Attendance", foreign_keys="Attendance.marked_by_user_id", back_populates="marked_by_user")
    marked_lessons = relationship("Lesson", foreign_keys="Lesson.cancelled_by_user_id", back_populates="cancelled_by_user")
    
    def __repr__(self):
        return f"<User(id={self.id}, telegram_id={self.telegram_id}, name={self.first_name} {self.last_name or ''}, role={self.role.value})>"


class Tariff(Base):
    __tablename__ = "tariffs"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    trainer_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    type = Column(SQLEnum(StudentType), nullable=False)
    price = Column(Integer, nullable=False)  # в копейках/центах
    period_days = Column(Integer, default=30, nullable=False)
    reminder_days_before = Column(Integer, default=3, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    
    # Relationships
    trainer = relationship("User", back_populates="tariffs")
    slots = relationship("TariffSlot", back_populates="tariff", cascade="all, delete-orphan")
    enrollments = relationship("Enrollment", back_populates="tariff")
    lessons = relationship("Lesson", back_populates="tariff")
    payments = relationship("Payment", back_populates="tariff")
    
    def __repr__(self):
        return f"<Tariff(id={self.id}, name={self.name}, type={self.type.value}, price={self.price})>"


class TariffSlot(Base):
    __tablename__ = "tariff_slots"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    tariff_id = Column(Integer, ForeignKey("tariffs.id"), nullable=False, index=True)
    weekday = Column(Integer, nullable=False)  # 1-7 (Пн-Вс)
    start_time = Column(Time, nullable=False)
    duration_min = Column(Integer, default=60, nullable=False)
    
    # Relationships
    tariff = relationship("Tariff", back_populates="slots")
    
    __table_args__ = (
        Index("ix_tariff_slots_tariff_weekday", "tariff_id", "weekday"),
    )
    
    def __repr__(self):
        return f"<TariffSlot(tariff_id={self.tariff_id}, weekday={self.weekday}, time={self.start_time})>"


class Enrollment(Base):
    __tablename__ = "enrollments"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    tariff_id = Column(Integer, ForeignKey("tariffs.id"), nullable=False, index=True)
    start_date = Column(Date, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    paid_until = Column(Date, nullable=True)  # кэш для скорости
    
    # Relationships
    student = relationship("User", back_populates="enrollments")
    tariff = relationship("Tariff", back_populates="enrollments")
    payments = relationship("Payment", back_populates="enrollment")
    
    __table_args__ = (
        Index("ix_enrollments_student_active", "student_id", "is_active"),
        Index("ix_enrollments_tariff_active", "tariff_id", "is_active"),
    )
    
    def __repr__(self):
        return f"<Enrollment(student_id={self.student_id}, tariff_id={self.tariff_id}, active={self.is_active})>"


class Lesson(Base):
    __tablename__ = "lessons"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    tariff_id = Column(Integer, ForeignKey("tariffs.id"), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    start_time = Column(Time, nullable=False)
    status = Column(SQLEnum(LessonStatus), default=LessonStatus.SCHEDULED, nullable=False)
    cancelled_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    
    # Relationships
    tariff = relationship("Tariff", back_populates="lessons")
    attendances = relationship("Attendance", back_populates="lesson", cascade="all, delete-orphan")
    cancelled_by_user = relationship("User", foreign_keys=[cancelled_by_user_id], back_populates="marked_lessons")
    
    __table_args__ = (
        Index("ix_lessons_tariff_date", "tariff_id", "date"),
        Index("ix_lessons_date_status", "date", "status"),
    )
    
    def __repr__(self):
        return f"<Lesson(id={self.id}, tariff_id={self.tariff_id}, date={self.date}, status={self.status.value})>"


class Attendance(Base):
    __tablename__ = "attendance"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    lesson_id = Column(Integer, ForeignKey("lessons.id"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(SQLEnum(AttendanceStatus), default=AttendanceStatus.NOT_MARKED, nullable=False)
    marked_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    marked_at = Column(DateTime, nullable=True)
    
    # Relationships
    lesson = relationship("Lesson", back_populates="attendances")
    student = relationship("User", foreign_keys=[student_id], back_populates="attendances")
    marked_by_user = relationship("User", foreign_keys=[marked_by_user_id], back_populates="marked_attendances")
    
    __table_args__ = (
        UniqueConstraint("lesson_id", "student_id", name="uq_attendance_lesson_student"),
        Index("ix_attendance_lesson_status", "lesson_id", "status"),
    )
    
    def __repr__(self):
        return f"<Attendance(lesson_id={self.lesson_id}, student_id={self.student_id}, status={self.status.value})>"


class Payment(Base):
    __tablename__ = "payments"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    tariff_id = Column(Integer, ForeignKey("tariffs.id"), nullable=False, index=True)
    enrollment_id = Column(Integer, ForeignKey("enrollments.id"), nullable=True, index=True)
    amount = Column(Integer, nullable=False)  # в копейках/центах
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    paid_at = Column(DateTime, default=func.now(), nullable=False)
    marked_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    note = Column(Text, nullable=True)
    
    # Relationships
    student = relationship("User", foreign_keys=[student_id])
    tariff = relationship("Tariff", back_populates="payments")
    enrollment = relationship("Enrollment", back_populates="payments")
    marked_by = relationship("User", foreign_keys=[marked_by_user_id], back_populates="payments_marked")
    
    __table_args__ = (
        Index("ix_payments_student_date", "student_id", "paid_at"),
    )
    
    def __repr__(self):
        return f"<Payment(student_id={self.student_id}, amount={self.amount}, period={self.period_start}-{self.period_end})>"


class NotificationLog(Base):
    __tablename__ = "notifications_log"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    type = Column(String(100), nullable=False)  # payment_reminder, attendance_reminder, daily_digest, etc.
    content = Column(Text, nullable=True)
    sent_at = Column(DateTime, default=func.now(), nullable=False)
    success = Column(Boolean, default=True, nullable=False)
    error_message = Column(Text, nullable=True)
    
    __table_args__ = (
        Index("ix_notifications_user_type_date", "user_id", "type", "sent_at"),
    )
    
    def __repr__(self):
        return f"<NotificationLog(user_id={self.user_id}, type={self.type}, sent_at={self.sent_at})>"