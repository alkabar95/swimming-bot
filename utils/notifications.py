"""Background notifications via APScheduler.

Jobs (all read the DB through ``db.session()`` and DM users through the shared
``Bot`` captured at setup time):

* ``payment_reminders``   — daily: warn students whose subscription is about to
  expire or has lapsed (window = tariff.reminder_days_before).
* ``attendance_reminders``— a few times a day: nudge the trainer about past
  lessons that still have unmarked attendance.
* ``daily_digest``        — daily: send the trainer today's lessons, debtors,
  and pending account requests.
* ``generate_lessons``    — daily: roll the lesson window forward for every
  active tariff so the schedule never runs dry.

Every send is recorded in ``NotificationLog`` and de-duplicated per calendar
day, so re-running a job (or overlapping triggers) will not spam users.
"""
import logging
from datetime import datetime, date, time, timedelta

from sqlalchemy import select, func
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from config.settings import settings
from db_models.database import db
from db_models.models import (
    User, UserRole, UserStatus,
    Tariff, Enrollment, Lesson, LessonStatus, Attendance, AttendanceStatus,
    NotificationLog,
)

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Send + de-dup helpers
# --------------------------------------------------------------------------- #

async def _sent_today(session, user_id: int, ntype: str, key: str = None) -> bool:
    """True if a successful notification of this type (optionally matching
    ``key`` inside its content) was already sent to the user today."""
    day_start = datetime.combine(date.today(), time.min)
    rows = (await session.execute(
        select(NotificationLog).where(
            NotificationLog.user_id == user_id,
            NotificationLog.type == ntype,
            NotificationLog.success == True,
            NotificationLog.sent_at >= day_start,
        )
    )).scalars().all()
    if key is None:
        return len(rows) > 0
    return any(r.content and key in r.content for r in rows)


async def _send(bot, session, *, user_id: int, telegram_id, ntype: str,
                text: str, key: str = None) -> bool:
    """Send a DM and log the outcome. Returns True on delivery.

    ``user_id`` is the internal users.id (for the log FK); ``telegram_id`` is
    the chat to message (may be None for manually-added roster accounts, in
    which case we skip silently)."""
    if telegram_id is None:
        return False
    log_content = f"[{key}] {text}" if key else text
    try:
        await bot.send_message(telegram_id, text)
        session.add(NotificationLog(
            user_id=user_id, type=ntype, content=log_content, success=True,
        ))
        await session.commit()
        return True
    except Exception as e:  # blocked bot, deactivated account, etc.
        session.add(NotificationLog(
            user_id=user_id, type=ntype, content=log_content,
            success=False, error_message=str(e)[:500],
        ))
        await session.commit()
        logger.warning("Notify failed user=%s type=%s: %s", user_id, ntype, e)
        return False


async def _active_trainers(session):
    return (await session.execute(
        select(User).where(
            User.role == UserRole.TRAINER,
            User.status == UserStatus.ACTIVE,
        )
    )).scalars().all()


def _money(cents: int) -> str:
    return f"{cents // 100} ₽"


# --------------------------------------------------------------------------- #
# Job: payment reminders (to students)
# --------------------------------------------------------------------------- #

async def payment_reminders(bot):
    sent = 0
    async with db.session() as session:
        rows = (await session.execute(
            select(Enrollment, Tariff, User)
            .join(Tariff, Enrollment.tariff_id == Tariff.id)
            .join(User, Enrollment.student_id == User.id)
            .where(Enrollment.is_active == True)
        )).all()

        today = date.today()
        for enr, tariff, student in rows:
            if student.status == UserStatus.BLOCKED:
                continue
            window = tariff.reminder_days_before or 3
            if enr.paid_until is None:
                due, msg_tail = True, "срок оплаты ещё не отмечен."
            else:
                days_left = (enr.paid_until - today).days
                if days_left > window:
                    due = False
                elif days_left < 0:
                    due, msg_tail = True, f"оплата просрочена на {-days_left} дн."
                elif days_left == 0:
                    due, msg_tail = True, "оплаченный период заканчивается сегодня."
                else:
                    due, msg_tail = True, f"оплаченный период заканчивается через {days_left} дн."
            if not due:
                continue

            key = f"enr{enr.id}"
            if await _sent_today(session, student.id, "payment_reminder", key):
                continue

            text = (
                f"🔔 <b>Напоминание об оплате</b>\n\n"
                f"Абонемент «{tariff.name}» ({_money(tariff.price)} / {tariff.period_days} дн.): {msg_tail}\n\n"
                f"Пожалуйста, свяжитесь с тренером для продления."
            )
            if await _send(bot, session, user_id=student.id,
                           telegram_id=student.telegram_id,
                           ntype="payment_reminder", text=text, key=key):
                sent += 1
    logger.info("payment_reminders: %s sent", sent)
    return sent


# --------------------------------------------------------------------------- #
# Job: attendance reminders (to trainers)
# --------------------------------------------------------------------------- #

async def attendance_reminders(bot):
    sent = 0
    async with db.session() as session:
        now = datetime.now()
        hours_after = settings.REMINDER_HOURS_AFTER_LESSON or 12
        cutoff = now - timedelta(hours=hours_after)

        # Past lessons still scheduled/done with any unmarked attendance.
        rows = (await session.execute(
            select(Lesson, Tariff)
            .join(Tariff, Lesson.tariff_id == Tariff.id)
            .where(
                Lesson.status != LessonStatus.CANCELLED,
                Lesson.date <= date.today(),
            )
        )).all()

        # Aggregate unmarked-lesson counts per trainer.
        per_trainer: dict[int, int] = {}
        for lesson, tariff in rows:
            lesson_dt = datetime.combine(lesson.date, lesson.start_time)
            if lesson_dt > cutoff:
                continue  # too recent, give staff time to mark
            unmarked = (await session.execute(
                select(func.count(Attendance.id)).where(
                    Attendance.lesson_id == lesson.id,
                    Attendance.status == AttendanceStatus.NOT_MARKED,
                )
            )).scalar()
            # Lessons with no attendance rows at all also count as "to mark".
            total = (await session.execute(
                select(func.count(Attendance.id)).where(
                    Attendance.lesson_id == lesson.id
                )
            )).scalar()
            if unmarked > 0 or total == 0:
                per_trainer[tariff.trainer_id] = per_trainer.get(tariff.trainer_id, 0) + 1

        for trainer in await _active_trainers(session):
            count = per_trainer.get(trainer.id, 0)
            if count == 0:
                continue
            if await _sent_today(session, trainer.id, "attendance_reminder"):
                continue
            text = (
                f"✅ <b>Не отмечена посещаемость</b>\n\n"
                f"Занятий без отметок: <b>{count}</b>.\n"
                f"Откройте «✅ Посещаемость», чтобы проставить присутствие."
            )
            if await _send(bot, session, user_id=trainer.id,
                           telegram_id=trainer.telegram_id,
                           ntype="attendance_reminder", text=text):
                sent += 1
    logger.info("attendance_reminders: %s sent", sent)
    return sent


# --------------------------------------------------------------------------- #
# Job: daily digest (to trainers)
# --------------------------------------------------------------------------- #

async def _build_digest(session, trainer: User) -> str:
    today = date.today()

    # Trainer's tariff ids.
    tariff_ids = (await session.execute(
        select(Tariff.id).where(Tariff.trainer_id == trainer.id)
    )).scalars().all()

    lessons_today = 0
    if tariff_ids:
        lessons_today = (await session.execute(
            select(func.count(Lesson.id)).where(
                Lesson.tariff_id.in_(tariff_ids),
                Lesson.date == today,
                Lesson.status != LessonStatus.CANCELLED,
            )
        )).scalar()

    # Debtors: active enrollments on this trainer's tariffs, paid_until lapsed/None.
    debtor_rows = (await session.execute(
        select(Enrollment).join(Tariff, Enrollment.tariff_id == Tariff.id).where(
            Tariff.trainer_id == trainer.id,
            Enrollment.is_active == True,
        )
    )).scalars().all()
    debtors = sum(1 for e in debtor_rows if e.paid_until is None or e.paid_until < today)

    pending = (await session.execute(
        select(func.count(User.id)).where(
            User.assigned_trainer_id == trainer.id,
            User.status == UserStatus.PENDING,
        )
    )).scalar()

    active_students = (await session.execute(
        select(func.count(User.id)).where(
            User.assigned_trainer_id == trainer.id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE,
        )
    )).scalar()

    lines = [
        f"📊 <b>Сводка на {today.strftime('%d.%m.%Y')}</b>\n",
        f"🏊 Занятий сегодня: <b>{lessons_today}</b>",
        f"👥 Активных учеников: <b>{active_students}</b>",
        f"💰 Должников: <b>{debtors}</b>",
    ]
    if pending:
        lines.append(f"📋 Новых заявок: <b>{pending}</b> — ждут подтверждения")
    return "\n".join(lines)


async def daily_digest(bot):
    sent = 0
    async with db.session() as session:
        for trainer in await _active_trainers(session):
            if await _sent_today(session, trainer.id, "daily_digest"):
                continue
            text = await _build_digest(session, trainer)
            if await _send(bot, session, user_id=trainer.id,
                           telegram_id=trainer.telegram_id,
                           ntype="daily_digest", text=text):
                sent += 1
    logger.info("daily_digest: %s sent", sent)
    return sent


async def send_digest_now(bot, trainer: User) -> bool:
    """On-demand digest for one trainer (used by the 🔔 button). Bypasses the
    once-a-day de-dup so the trainer can always pull a fresh copy."""
    async with db.session() as session:
        text = await _build_digest(session, trainer)
        return await _send(bot, session, user_id=trainer.id,
                           telegram_id=trainer.telegram_id,
                           ntype="daily_digest_manual", text=text)


# --------------------------------------------------------------------------- #
# Job: roll lesson window forward
# --------------------------------------------------------------------------- #

async def generate_lessons(bot=None, days_ahead: int = 21):
    from handlers.schedule import ensure_lessons_for_tariff
    created_total = 0
    async with db.session() as session:
        tariff_ids = (await session.execute(
            select(Tariff.id).where(Tariff.is_active == True)
        )).scalars().all()
    for tid in tariff_ids:
        async with db.session() as session:
            created_total += await ensure_lessons_for_tariff(tid, session, days_ahead=days_ahead)
    logger.info("generate_lessons: %s created", created_total)
    return created_total


# --------------------------------------------------------------------------- #
# Scheduler wiring
# --------------------------------------------------------------------------- #

def setup_scheduler(bot) -> AsyncIOScheduler:
    """Create, configure and START an AsyncIOScheduler bound to ``bot``."""
    tz = settings.SCHEDULER_TIMEZONE or "Europe/Moscow"
    scheduler = AsyncIOScheduler(timezone=tz)

    digest_hour = settings.DAILY_DIGEST_HOUR if settings.DAILY_DIGEST_HOUR is not None else 8

    scheduler.add_job(
        generate_lessons, CronTrigger(hour=3, minute=0, timezone=tz),
        kwargs={"bot": bot}, id="generate_lessons", replace_existing=True,
    )
    scheduler.add_job(
        payment_reminders, CronTrigger(hour=digest_hour, minute=0, timezone=tz),
        kwargs={"bot": bot}, id="payment_reminders", replace_existing=True,
    )
    scheduler.add_job(
        daily_digest, CronTrigger(hour=digest_hour, minute=5, timezone=tz),
        kwargs={"bot": bot}, id="daily_digest", replace_existing=True,
    )
    # Attendance nudges a few times a day (10:00, 15:00, 20:00).
    scheduler.add_job(
        attendance_reminders, CronTrigger(hour="10,15,20", minute=0, timezone=tz),
        kwargs={"bot": bot}, id="attendance_reminders", replace_existing=True,
    )

    scheduler.start()
    logger.info("Scheduler started (tz=%s, digest_hour=%s)", tz, digest_hour)
    return scheduler
