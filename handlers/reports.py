"""Weekly / monthly reports.

Trainer & assistant get a full operational report (lessons, attendance,
finance, per-tariff and per-student breakdowns) over their whole roster.
Student gets a full report of their OWN attendance over the period.

Period scoping uses the same rule as finance/dashboard:
``trainer_id = user.id if TRAINER else user.assigned_trainer_id``.

All report bodies are pure ``async`` builders returning a string, so they can
be unit-tested against a real DB session without the Telegram layer.
"""
from calendar import monthrange
from datetime import date, timedelta

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select, func

from handlers.filters import AssistantFilter, StudentFilter
from db_models.models import (
    User, UserRole, UserStatus, StudentType,
    Tariff, Enrollment, Lesson, LessonStatus, Attendance, AttendanceStatus, Payment,
)
from utils.dates import ru_date, ru_month, fmt_dmy_wd, plural_ru

router = Router(name="reports")


# --------------------------------------------------------------------------- #
# Period helpers
# --------------------------------------------------------------------------- #

def week_bounds(anchor: date, offset_weeks: int = 0) -> tuple[date, date]:
    """Monday..Sunday of the week containing ``anchor`` shifted by weeks."""
    monday = anchor - timedelta(days=anchor.weekday()) + timedelta(weeks=offset_weeks)
    return monday, monday + timedelta(days=6)


def month_bounds(anchor: date, offset_months: int = 0) -> tuple[date, date]:
    """First..last day of the month containing ``anchor`` shifted by months."""
    y, m = anchor.year, anchor.month + offset_months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    first = date(y, m, 1)
    last = date(y, m, monthlen := monthrange(y, m)[1])
    return first, last


def _trainer_scope(user: User) -> int:
    return user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id


def _money(cents) -> str:
    return f"{(cents or 0) // 100} ₽"


def _rate(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "—"


def _att_icon_line(present, absent, not_marked) -> str:
    return f"✅ {present}  ❌ {absent}  ⬜ {not_marked}"


# --------------------------------------------------------------------------- #
# Trainer / assistant report
# --------------------------------------------------------------------------- #

async def build_staff_report(session, user: User, start: date, end: date, title: str) -> str:
    tid = _trainer_scope(user)

    # Trainer's tariff ids + names.
    trows = (await session.execute(
        select(Tariff.id, Tariff.name, Tariff.type).where(Tariff.trainer_id == tid)
    )).all()
    tariff_ids = [r[0] for r in trows]
    tariff_meta = {r[0]: (r[1], r[2]) for r in trows}

    # --- Lessons in period, by status ---
    lessons = []
    if tariff_ids:
        lessons = (await session.execute(
            select(Lesson).where(
                Lesson.tariff_id.in_(tariff_ids),
                Lesson.date >= start, Lesson.date <= end,
            )
        )).scalars().all()
    done = sum(1 for l in lessons if l.status == LessonStatus.DONE)
    scheduled = sum(1 for l in lessons if l.status == LessonStatus.SCHEDULED)
    cancelled = sum(1 for l in lessons if l.status == LessonStatus.CANCELLED)
    lesson_ids = [l.id for l in lessons]

    # --- Attendance in period ---
    atts = []
    if lesson_ids:
        atts = (await session.execute(
            select(Attendance).where(Attendance.lesson_id.in_(lesson_ids))
        )).scalars().all()
    present = sum(1 for a in atts if a.status == AttendanceStatus.PRESENT)
    absent = sum(1 for a in atts if a.status == AttendanceStatus.ABSENT)
    not_marked = sum(1 for a in atts if a.status == AttendanceStatus.NOT_MARKED)
    marked = present + absent

    # --- Students: active + new in period ---
    students = (await session.execute(
        select(User).where(
            User.assigned_trainer_id == tid,
            User.role == UserRole.STUDENT,
        )
    )).scalars().all()
    active_students = [s for s in students if s.status == UserStatus.ACTIVE]
    child = sum(1 for s in active_students if s.student_type == StudentType.CHILD)
    adult = sum(1 for s in active_students if s.student_type == StudentType.ADULT)
    new_in_period = sum(
        1 for s in students
        if s.confirmed_at and start <= s.confirmed_at.date() <= end
    )

    # --- Finance in period ---
    student_ids = [s.id for s in students]
    pay_rows = []
    if student_ids:
        pay_rows = (await session.execute(
            select(Payment).where(
                Payment.student_id.in_(student_ids),
                Payment.paid_at >= date_to_dt(start),
                Payment.paid_at < date_to_dt(end + timedelta(days=1)),
            )
        )).scalars().all()
    pay_total = sum(p.amount for p in pay_rows)
    pay_count = len(pay_rows)

    # Debtors as of end-of-period.
    enrolls = []
    if student_ids:
        enrolls = (await session.execute(
            select(Enrollment).where(
                Enrollment.student_id.in_(student_ids),
                Enrollment.is_active == True,
            )
        )).scalars().all()
    debtors = sum(1 for e in enrolls if e.paid_until is None or e.paid_until < end)

    # --- Compose ---
    role_ru = "тренера" if user.role == UserRole.TRAINER else "помощника"
    lines = [
        f"📈 <b>{title}</b>",
        f"<i>Отчёт для {role_ru} · {ru_date(start)} — {ru_date(end)}</i>",
        "",
        "🏊 <b>Занятия</b>",
        f"  Всего: {len(lessons)}  (проведено {done}, запланировано {scheduled}, отменено {cancelled})",
        "",
        "✅ <b>Посещаемость</b>",
        f"  {_att_icon_line(present, absent, not_marked)}",
        f"  Отмечено: {marked} из {len(atts)}   Явка: {_rate(present, marked)}",
        "  <i>Явка — только по отметкам тренера; ⬜ (без отметки) не засчитывается.</i>",
        "",
        "👥 <b>Ученики</b>",
        f"  Активных: {len(active_students)} (👶 {child}, 🧑 {adult})",
        f"  Новых за период: {new_in_period}",
        "",
        "💰 <b>Финансы</b>",
        f"  Поступления: {_money(pay_total)} ({pay_count} {plural_ru(pay_count, 'платёж', 'платежа', 'платежей')})",
        f"  Должников на конец периода: {debtors}",
    ]

    # --- Per-tariff breakdown ---
    if tariff_ids:
        lines += ["", "📦 <b>По тарифам</b>"]
        # map lesson_id -> tariff_id for attendance grouping
        lesson_tariff = {l.id: l.tariff_id for l in lessons}
        for t_id in tariff_ids:
            t_name, t_type = tariff_meta[t_id]
            t_lessons = [l for l in lessons if l.tariff_id == t_id]
            if not t_lessons:
                continue
            t_done = sum(1 for l in t_lessons if l.status == LessonStatus.DONE)
            t_att = [a for a in atts if lesson_tariff.get(a.lesson_id) == t_id]
            t_present = sum(1 for a in t_att if a.status == AttendanceStatus.PRESENT)
            t_marked = sum(1 for a in t_att if a.status in (AttendanceStatus.PRESENT, AttendanceStatus.ABSENT))
            icon = "👶" if t_type == StudentType.CHILD else "🧑"
            lines.append(
                f"  {icon} {t_name}: занятий {len(t_lessons)} (пров. {t_done}), "
                f"явка {_rate(t_present, t_marked)}"
            )

    # --- Per-student breakdown ---
    if atts:
        lines += ["", "🧑‍🎓 <b>По ученикам</b>"]
        by_student: dict[int, list] = {}
        for a in atts:
            by_student.setdefault(a.student_id, []).append(a)
        name_by_id = {s.id: f"{s.first_name} {s.last_name or ''}".strip() for s in students}
        # sort by attendance rate desc, then name
        def srate(items):
            p = sum(1 for a in items if a.status == AttendanceStatus.PRESENT)
            m = sum(1 for a in items if a.status in (AttendanceStatus.PRESENT, AttendanceStatus.ABSENT))
            return (p / m) if m else -1
        for sid in sorted(by_student, key=lambda s: (-srate(by_student[s]), name_by_id.get(s, ""))):
            items = by_student[sid]
            p = sum(1 for a in items if a.status == AttendanceStatus.PRESENT)
            ab = sum(1 for a in items if a.status == AttendanceStatus.ABSENT)
            nm = sum(1 for a in items if a.status == AttendanceStatus.NOT_MARKED)
            m = p + ab
            nm_tail = f", ⬜ {nm}" if nm else ""
            lines.append(
                f"  {name_by_id.get(sid, '#'+str(sid))}: "
                f"✅ {p} / ❌ {ab}{nm_tail}  (явка {_rate(p, m)})"
            )

    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Student report
# --------------------------------------------------------------------------- #

async def build_student_report(session, student: User, start: date, end: date, title: str) -> str:
    # All attendance rows of this student for lessons in the period.
    rows = (await session.execute(
        select(Attendance, Lesson, Tariff)
        .join(Lesson, Attendance.lesson_id == Lesson.id)
        .join(Tariff, Lesson.tariff_id == Tariff.id)
        .where(
            Attendance.student_id == student.id,
            Lesson.date >= start, Lesson.date <= end,
        )
        .order_by(Lesson.date, Lesson.start_time)
    )).all()

    present = sum(1 for a, l, t in rows if a.status == AttendanceStatus.PRESENT and l.status != LessonStatus.CANCELLED)
    absent = sum(1 for a, l, t in rows if a.status == AttendanceStatus.ABSENT and l.status != LessonStatus.CANCELLED)
    not_marked = sum(1 for a, l, t in rows if a.status == AttendanceStatus.NOT_MARKED and l.status != LessonStatus.CANCELLED)
    cancelled = sum(1 for a, l, t in rows if l.status == LessonStatus.CANCELLED)
    marked = present + absent

    lines = [
        f"📈 <b>{title}</b>",
        f"<i>{student.first_name}, {ru_date(start)} — {ru_date(end)}</i>",
        "",
        "✅ <b>Ваша посещаемость</b>",
        f"  Занятий в периоде: {len(rows)}",
        f"  {_att_icon_line(present, absent, not_marked)}",
    ]
    if cancelled:
        lines.append(f"  🚫 Отменённых: {cancelled}")
    lines.append(f"  Явка: <b>{_rate(present, marked)}</b>" + (f" ({present} из {marked})" if marked else ""))

    # Per-tariff breakdown.
    by_tariff: dict[int, dict] = {}
    tname: dict[int, tuple] = {}
    for a, l, t in rows:
        if l.status == LessonStatus.CANCELLED:
            continue
        d = by_tariff.setdefault(t.id, {"p": 0, "a": 0, "n": 0})
        tname[t.id] = (t.name, t.type)
        if a.status == AttendanceStatus.PRESENT:
            d["p"] += 1
        elif a.status == AttendanceStatus.ABSENT:
            d["a"] += 1
        else:
            d["n"] += 1
    if by_tariff:
        lines += ["", "📦 <b>По тарифам</b>"]
        for t_id, d in by_tariff.items():
            nm, ty = tname[t_id]
            icon = "👶" if ty == StudentType.CHILD else "🧑"
            m = d["p"] + d["a"]
            lines.append(f"  {icon} {nm}: ✅ {d['p']} / ❌ {d['a']}  (явка {_rate(d['p'], m)})")

    # Detailed lesson log.
    if rows:
        lines += ["", "🗒 <b>Занятия</b>"]
        for a, l, t in rows:
            if l.status == LessonStatus.CANCELLED:
                st = "🚫 отменено"
            elif a.status == AttendanceStatus.PRESENT:
                st = "✅ присутствовал"
            elif a.status == AttendanceStatus.ABSENT:
                st = "❌ пропуск"
            else:
                st = "⬜ без отметки"
            lines.append(f"  {fmt_dmy_wd(l.date)} {l.start_time.strftime('%H:%M')} — {t.name}: {st}")
    else:
        lines += ["", "<i>В этом периоде занятий не было.</i>"]

    # Payment status now.
    enr = (await session.execute(
        select(Enrollment).where(
            Enrollment.student_id == student.id,
            Enrollment.is_active == True,
        )
    )).scalars().all()
    if enr:
        lines += ["", "💰 <b>Оплата</b>"]
        today = date.today()
        for e in enr:
            if e.paid_until is None:
                lines.append("  ⚠️ Период оплаты не отмечен")
            elif e.paid_until < today:
                lines.append(f"  ❌ Долг с {e.paid_until.strftime('%d.%m.%Y')}")
            else:
                lines.append(f"  ✅ Оплачено до {e.paid_until.strftime('%d.%m.%Y')}")

    return "\n".join(lines)


# small helper to compare DateTime column against a date boundary
def date_to_dt(d: date):
    from datetime import datetime, time
    return datetime.combine(d, time.min)


# --------------------------------------------------------------------------- #
# Handlers
# --------------------------------------------------------------------------- #

def _period_kb() -> InlineKeyboardBuilder:
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📅 Эта неделя", callback_data="rep:tw"))
    builder.add(InlineKeyboardButton(text="📅 Прошлая неделя", callback_data="rep:lw"))
    builder.add(InlineKeyboardButton(text="🗓 Этот месяц", callback_data="rep:tm"))
    builder.add(InlineKeyboardButton(text="🗓 Прошлый месяц", callback_data="rep:lm"))
    builder.adjust(2)
    return builder


@router.message(F.text == "📈 Отчёты", AssistantFilter())
async def reports_menu_staff(message: Message, session, db_user=None):
    if db_user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    await message.answer("📈 <b>Отчёты</b>\n\nВыберите период:", reply_markup=_period_kb().as_markup())


@router.message(F.text == "📈 Мой отчёт", StudentFilter())
async def reports_menu_student(message: Message, session, db_user=None):
    if db_user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    await message.answer("📈 <b>Мой отчёт</b>\n\nВыберите период:", reply_markup=_period_kb().as_markup())


def _resolve_period(code: str):
    today = date.today()
    if code == "tw":
        s, e = week_bounds(today, 0);  return s, e, "Отчёт за неделю"
    if code == "lw":
        s, e = week_bounds(today, -1); return s, e, "Отчёт за прошлую неделю"
    if code == "tm":
        s, e = month_bounds(today, 0); return s, e, f"Отчёт за {ru_month(s)}"
    if code == "lm":
        s, e = month_bounds(today, -1); return s, e, f"Отчёт за {ru_month(s)}"
    return None


@router.callback_query(F.data.startswith("rep:"))
async def produce_report(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    code = callback.data.split(":")[1]
    resolved = _resolve_period(code)
    if resolved is None:
        await callback.answer("Неизвестный период", show_alert=True)
        return
    start, end, title = resolved

    await callback.answer("Собираю отчёт…")
    if db_user.role == UserRole.STUDENT:
        text = await build_student_report(session, db_user, start, end, title)
    else:
        text = await build_staff_report(session, db_user, start, end, title)

    # Telegram message hard limit is 4096 chars; chunk on line boundaries.
    for chunk in _chunk(text, 3900):
        await callback.message.answer(chunk)


def _chunk(text: str, limit: int):
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out
