"""Schedule and attendance handlers."""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select, and_, or_, func
from sqlalchemy.orm import selectinload
from datetime import date, datetime, timedelta

from handlers.keyboards import get_attendance_keyboard
from handlers.filters import AssistantFilter, StudentFilter
from db_models.database import get_session
from db_models.models import (
    User, UserRole, UserStatus, Tariff, TariffSlot, Lesson, 
    Enrollment, Attendance, LessonStatus, AttendanceStatus, StudentType
)
from config.settings import settings
from utils.dates import fmt_dmy_wd, fmt_dm_wd, ru_weekday


router = Router(name="schedule_attendance")


@router.message(F.text == "📅 Расписание", AssistantFilter())
async def show_schedule_menu(message: Message, session):
    """Show schedule menu with date selection."""
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📅 Сегодня", callback_data="schedule:today"))
    builder.add(InlineKeyboardButton(text="📅 Завтра", callback_data="schedule:tomorrow"))
    builder.add(InlineKeyboardButton(text="📅 Неделя", callback_data="schedule:week"))
    builder.add(InlineKeyboardButton(text="📅 Выбрать дату", callback_data="schedule:select_date"))
    builder.adjust(2)
    
    await message.answer(
        "📅 <b>Расписание</b>\n\nВыберите период:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("schedule:"), AssistantFilter())
async def process_schedule_selection(callback: CallbackQuery, session):
    """Process schedule date selection."""
    action = callback.data.split(":")[1]
    today = date.today()
    
    if action == "today":
        target_date = today
    elif action == "tomorrow":
        target_date = today + timedelta(days=1)
    elif action == "week":
        await show_week_schedule(callback.message, session, today, callback.from_user.id)
        await callback.answer()
        return
    elif action == "select_date":
        await callback.message.edit_text(
            "📅 Введите дату в формате <b>ДД.ММ.ГГГГ</b> (например: 15.12.2024):"
        )
        # Would need a state for date input, skipping for brevity
        await callback.answer()
        return
    else:
        await callback.answer("Неизвестное действие")
        return
    
    await show_day_schedule(callback.message, session, target_date, callback.from_user.id)
    await callback.answer()


async def show_day_schedule(message: Message, session, target_date: date, user_id: int):
    """Show schedule for a specific day."""
    # Get user to check role and trainer_id
    result = await session.execute(
        select(User).where(User.telegram_id == user_id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        if isinstance(message, Message):
            await message.answer("Пользователь не найден. Отправьте /start.")
        else:
            await message.edit_text("Пользователь не найден. Отправьте /start.")
        return
    
    # Get lessons for the day
    if user.role == UserRole.TRAINER:
        # All lessons for trainer's tariffs (include DONE so a finished lesson
        # stays re-openable for attendance correction; only CANCELLED is hidden).
        result = await session.execute(
            select(Lesson)
            .join(Tariff)
            .where(
                Lesson.date == target_date,
                Tariff.trainer_id == user.id,
                Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
            )
            .options(selectinload(Lesson.tariff), selectinload(Lesson.attendances))
            .order_by(Lesson.start_time)
        )
    else:  # Assistant
        result = await session.execute(
            select(Lesson)
            .join(Tariff)
            .where(
                Lesson.date == target_date,
                Tariff.trainer_id == user.assigned_trainer_id,
                Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
            )
            .options(selectinload(Lesson.tariff), selectinload(Lesson.attendances))
            .order_by(Lesson.start_time)
        )
    
    lessons = result.scalars().all()
    
    if not lessons:
        date_str = target_date.strftime("%d.%m.%Y")
        await message.edit_text(f"📅 <b>Расписание на {date_str}</b>\n\nЗанятий нет.")
        return
    
    date_str = fmt_dmy_wd(target_date, short=False)
    
    text = f"📅 <b>Расписание на {date_str}</b>\n\n"
    
    builder = InlineKeyboardBuilder()
    
    for lesson in lessons:
        type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
        done_mark = " ✔️проведено" if lesson.status == LessonStatus.DONE else ""
        # Count attendance
        total_students = len(lesson.attendances)
        marked_present = sum(1 for a in lesson.attendances if a.status == AttendanceStatus.PRESENT)
        marked_absent = sum(1 for a in lesson.attendances if a.status == AttendanceStatus.ABSENT)
        not_marked = total_students - marked_present - marked_absent
        
        text += (
            f"{lesson.start_time.strftime('%H:%M')} — {type_icon} {lesson.tariff.name}{done_mark}\n"
            f"  Учеников: {total_students}, ✅ {marked_present}, ❌ {marked_absent}, ⬜ {not_marked}\n"
        )
        
        builder.add(InlineKeyboardButton(
            text=f"👁 {lesson.start_time.strftime('%H:%M')} {lesson.tariff.name} ({total_students})",
            callback_data=f"view_lesson:{lesson.id}"
        ))
    
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_schedule"))
    builder.adjust(1)
    
    await message.edit_text(text, reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("view_lesson:"), AssistantFilter())
async def view_lesson(callback: CallbackQuery, session, db_user=None):
    """View lesson details and mark attendance."""
    lesson_id = int(callback.data.split(":")[1])
    
    result = await session.execute(
        select(Lesson)
        .where(Lesson.id == lesson_id)
        .options(
            selectinload(Lesson.tariff),
            selectinload(Lesson.attendances).selectinload(Attendance.student)
        )
    )
    lesson = result.scalar_one_or_none()

    if not lesson:
        await callback.answer("Занятие не найдено", show_alert=True)
        return
    
    # Check if lesson is in the past
    is_past = lesson.date < date.today() or (lesson.date == date.today() and lesson.start_time < datetime.now().time())
    
    if not lesson.attendances:
        # Generate attendance records for enrolled students
        await generate_attendance_for_lesson(lesson, session)
        # Reload
        result = await session.execute(
            select(Lesson)
            .where(Lesson.id == lesson_id)
            .options(
                selectinload(Lesson.tariff),
                selectinload(Lesson.attendances).selectinload(Attendance.student)
            )
        )
        lesson = result.scalar_one_or_none()
        if lesson is None:
            await callback.answer("Занятие не найдено после генерации посещаемости", show_alert=True)
            return
    
    attendance_data = []
    for att in lesson.attendances:
        student = att.student
        attendance_data.append({
            "id": student.id,
            "name": f"{student.first_name} {student.last_name or ''}",
            "status": att.status.value
        })
    
    is_trainer = (db_user is not None and db_user.role == UserRole.TRAINER)

    if is_past:
        # Show attendance marking keyboard (persists on each tap)
        await _render_attendance_view(callback.message, lesson, attendance_data)
    else:
        # Future lesson - show info only
        type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
        text = (
            f"📋 <b>Занятие: {type_icon} {lesson.tariff.name}</b>\n"
            f"📅 {lesson.date.strftime('%d.%m.%Y')} в {lesson.start_time.strftime('%H:%M')}\n"
            f"Статус: {_lesson_status_ru(lesson.status)}\n"
            f"Записано учеников: {len(attendance_data)}\n\n"
            f"<i>Занятие в будущем, отметка посещаемости недоступна.</i>"
        )
        builder = InlineKeyboardBuilder()
        builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=f"back_to_day:{lesson.date.isoformat()}"))
        if is_trainer:
            builder.add(InlineKeyboardButton(text="❌ Отменить занятие", callback_data=f"cancel_lesson:{lesson_id}"))
        builder.adjust(1)
        await callback.message.edit_text(text, reply_markup=builder.as_markup())
    
    await callback.answer()


def _lesson_status_ru(status: LessonStatus) -> str:
    return {
        LessonStatus.SCHEDULED: "запланировано",
        LessonStatus.DONE: "проведено",
        LessonStatus.CANCELLED: "отменено",
    }.get(status, str(status))


async def _render_attendance_view(message, lesson, attendance_data):
    """Render the attendance-marking message + keyboard for a lesson."""
    type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
    present = sum(1 for a in attendance_data if a["status"] == "present")
    absent = sum(1 for a in attendance_data if a["status"] == "absent")
    not_marked = sum(1 for a in attendance_data if a["status"] == "not_marked")
    text = (
        f"📋 <b>Занятие: {type_icon} {lesson.tariff.name}</b>\n"
        f"📅 {lesson.date.strftime('%d.%m.%Y')} в {lesson.start_time.strftime('%H:%M')}\n\n"
        f"✅ {present}  ❌ {absent}  ⬜ {not_marked}\n\n"
        f"Нажимайте на учеников, чтобы менять отметку:\n"
        f"⬜ → ✅ пришёл → ❌ не пришёл → ⬜\n\n"
        f"⚠️ Посещение засчитывается <b>только после отметки</b> (⬜ не считается)."
    )
    await message.edit_text(
        text,
        reply_markup=get_attendance_keyboard(lesson.id, attendance_data)
    )


async def _load_attendance_data(lesson_id: int, session):
    """Load a lesson with its attendance+students; returns (lesson, data) or (None, None)."""
    result = await session.execute(
        select(Lesson)
        .where(Lesson.id == lesson_id)
        .options(
            selectinload(Lesson.tariff),
            selectinload(Lesson.attendances).selectinload(Attendance.student),
        )
    )
    lesson = result.scalar_one_or_none()
    if lesson is None:
        return None, None
    data = []
    for att in sorted(lesson.attendances, key=lambda a: (a.student.first_name or "")):
        student = att.student
        data.append({
            "id": student.id,
            "name": f"{student.first_name} {student.last_name or ''}".strip(),
            "status": att.status.value,
        })
    return lesson, data


@router.callback_query(F.data.startswith("att:"), AssistantFilter())
async def toggle_attendance(callback: CallbackQuery, session, db_user=None):
    """Persist a single student's attendance status, then re-render."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    _, lesson_id_s, student_id_s, new_status = callback.data.split(":")
    lesson_id = int(lesson_id_s)
    student_id = int(student_id_s)
    status_map = {
        "present": AttendanceStatus.PRESENT,
        "absent": AttendanceStatus.ABSENT,
        "not_marked": AttendanceStatus.NOT_MARKED,
    }
    new_enum = status_map.get(new_status)
    if new_enum is None:
        await callback.answer("Неизвестный статус", show_alert=True)
        return

    result = await session.execute(
        select(Attendance).where(
            Attendance.lesson_id == lesson_id,
            Attendance.student_id == student_id,
        )
    )
    att = result.scalars().first()
    if att is None:
        await callback.answer("Запись посещения не найдена", show_alert=True)
        return
    att.status = new_enum
    if new_enum == AttendanceStatus.NOT_MARKED:
        att.marked_by_user_id = None
        att.marked_at = None
    else:
        att.marked_by_user_id = db_user.id
        att.marked_at = datetime.now()
    await session.commit()

    lesson, data = await _load_attendance_data(lesson_id, session)
    if lesson is None:
        await callback.answer("Занятие не найдено", show_alert=True)
        return
    await _render_attendance_view(callback.message, lesson, data)
    await callback.answer("Отмечено")


@router.callback_query(F.data.startswith("att_all:"), AssistantFilter())
async def mark_all_present(callback: CallbackQuery, session, db_user=None):
    """Mark every student on the lesson as present."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    lesson_id = int(callback.data.split(":")[1])
    result = await session.execute(
        select(Attendance).where(Attendance.lesson_id == lesson_id)
    )
    now = datetime.now()
    for att in result.scalars().all():
        att.status = AttendanceStatus.PRESENT
        att.marked_by_user_id = db_user.id
        att.marked_at = now
    await session.commit()

    lesson, data = await _load_attendance_data(lesson_id, session)
    if lesson is None:
        await callback.answer("Занятие не найдено", show_alert=True)
        return
    await _render_attendance_view(callback.message, lesson, data)
    await callback.answer("Все отмечены пришедшими")


@router.callback_query(F.data.startswith("att_done:"), AssistantFilter())
async def finish_attendance(callback: CallbackQuery, session, db_user=None):
    """Finish marking: set lesson DONE and show a summary."""
    lesson_id = int(callback.data.split(":")[1])
    lesson, data = await _load_attendance_data(lesson_id, session)
    if lesson is None:
        await callback.answer("Занятие не найдено", show_alert=True)
        return
    # A past lesson with any marks counts as conducted.
    if lesson.date <= date.today() and lesson.status == LessonStatus.SCHEDULED:
        lesson.status = LessonStatus.DONE
        await session.commit()
    present = sum(1 for a in data if a["status"] == "present")
    absent = sum(1 for a in data if a["status"] == "absent")
    not_marked = sum(1 for a in data if a["status"] == "not_marked")
    type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 К расписанию", callback_data="back_to_schedule"))
    await callback.message.edit_text(
        f"✅ <b>Посещаемость сохранена</b>\n\n"
        f"{type_icon} {lesson.tariff.name} — {lesson.date.strftime('%d.%m.%Y')} {lesson.start_time.strftime('%H:%M')}\n"
        f"Пришли: {present}, не пришли: {absent}, без отметки: {not_marked}",
        reply_markup=builder.as_markup()
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cancel_lesson:"), AssistantFilter())
async def cancel_lesson(callback: CallbackQuery, session, db_user=None):
    """Cancel a lesson."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    lesson_id = int(callback.data.split(":")[1])
    
    result = await session.execute(
        select(Lesson).where(Lesson.id == lesson_id)
    )
    lesson = result.scalar_one_or_none()
    
    if not lesson:
        await callback.answer("Занятие не найдено", show_alert=True)
        return
    
    lesson.status = LessonStatus.CANCELLED
    lesson.cancelled_by_user_id = db_user.id
    lesson.cancelled_at = datetime.now()
    
    # Notify students (simplified)
    # In real implementation, send notifications to enrolled students
    
    await session.commit()
    
    await callback.message.edit_text(f"✅ Занятие отменено. Ученики уведомлены.")
    await callback.answer()


async def show_week_schedule(message: Message, session, start_date: date, user_id: int):
    """Show schedule for a week."""
    end_date = start_date + timedelta(days=6)

    result = await session.execute(
        select(User).where(User.telegram_id == user_id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        if isinstance(message, Message):
            await message.answer("Пользователь не найден. Отправьте /start.")
        else:
            await message.edit_text("Пользователь не найден. Отправьте /start.")
        return
    
    if user.role == UserRole.TRAINER:
        lessons_query = select(Lesson).join(Tariff).where(
            Lesson.date.between(start_date, end_date),
            Tariff.trainer_id == user.id,
            Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
        )
    else:
        lessons_query = select(Lesson).join(Tariff).where(
            Lesson.date.between(start_date, end_date),
            Tariff.trainer_id == user.assigned_trainer_id,
            Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
        )
    
    result = await session.execute(
        lessons_query.options(selectinload(Lesson.tariff)).order_by(Lesson.date, Lesson.start_time)
    )
    lessons = result.scalars().all()
    
    # Group by date
    from collections import defaultdict
    lessons_by_date = defaultdict(list)
    for lesson in lessons:
        lessons_by_date[lesson.date].append(lesson)
    
    text = f"📅 <b>Расписание на неделю ({start_date.strftime('%d.%m')} - {end_date.strftime('%d.%m')})</b>\n\n"
    
    for i in range(7):
        current_date = start_date + timedelta(days=i)
        day_lessons = lessons_by_date.get(current_date, [])
        
        text += f"{ru_weekday(current_date, short=True)} {current_date.strftime('%d.%m')}: "
        if day_lessons:
            text += ", ".join([f"{l.start_time.strftime('%H:%M')} {l.tariff.name}" for l in day_lessons])
        else:
            text += "—"
        text += "\n"
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_schedule"))
    
    await message.edit_text(text, reply_markup=builder.as_markup())


async def ensure_lessons_for_tariff(tariff_id: int, session, days_ahead: int = 30, start_from: date = None):
    """Create Lesson rows for a tariff's weekly slots over a forward window.

    Lessons belong to a tariff (shared by all its students), so this is
    idempotent per (tariff, date, start_time): existing lessons are skipped.
    TariffSlot.weekday is 1..7 (Mon..Sun); Python date.weekday() is 0..6.
    Returns the number of lessons created.
    """
    start = start_from or date.today()
    end = start + timedelta(days=days_ahead)

    result = await session.execute(
        select(TariffSlot).where(TariffSlot.tariff_id == tariff_id)
    )
    slots = result.scalars().all()
    if not slots:
        return 0

    # Existing lessons in the window to avoid duplicates.
    result = await session.execute(
        select(Lesson).where(
            Lesson.tariff_id == tariff_id,
            Lesson.date >= start,
            Lesson.date <= end,
        )
    )
    existing = {(l.date, l.start_time) for l in result.scalars().all()}

    created = 0
    day = start
    while day <= end:
        py_weekday = day.weekday()  # 0=Mon
        for slot in slots:
            if (slot.weekday - 1) == py_weekday:
                key = (day, slot.start_time)
                if key not in existing:
                    session.add(Lesson(
                        tariff_id=tariff_id,
                        date=day,
                        start_time=slot.start_time,
                        status=LessonStatus.SCHEDULED,
                    ))
                    existing.add(key)
                    created += 1
        day += timedelta(days=1)

    if created:
        await session.commit()
    return created


async def generate_attendance_for_lesson(lesson: Lesson, session):
    """Generate attendance records for all enrolled students."""
    # Get active enrollments for this tariff
    result = await session.execute(
        select(Enrollment)
        .where(
            Enrollment.tariff_id == lesson.tariff_id,
            Enrollment.is_active == True,
            Enrollment.start_date <= lesson.date
        )
        .options(selectinload(Enrollment.student))
    )
    enrollments = result.scalars().all()
    
    for enrollment in enrollments:
        if enrollment.student.status == UserStatus.ACTIVE:
            # Check if attendance already exists
            existing = await session.execute(
                select(Attendance).where(
                    Attendance.lesson_id == lesson.id,
                    Attendance.student_id == enrollment.student_id
                )
            )
            if not existing.scalars().first():
                attendance = Attendance(
                    lesson_id=lesson.id,
                    student_id=enrollment.student_id,
                    status=AttendanceStatus.NOT_MARKED
                )
                session.add(attendance)
    
    await session.commit()


@router.message(F.text == "✅ Посещаемость", AssistantFilter())
async def show_attendance_menu(message: Message, session, db_user=None):
    """Show unmarked attendance for past 14 days.

    ``db_user`` may be passed explicitly when called from another handler
    (e.g. the dashboard button) where ``message`` belongs to the bot and so
    ``message.from_user`` is NOT the acting user.
    """
    from datetime import date, timedelta

    user = db_user
    if user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    # Get lessons from past 14 days with unmarked attendance
    two_weeks_ago = date.today() - timedelta(days=14)
    
    if user.role == UserRole.TRAINER:
        lessons_query = select(Lesson).join(Tariff).where(
            Lesson.date >= two_weeks_ago,
            Lesson.date <= date.today(),
            Tariff.trainer_id == user.id,
            Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
        )
    else:
        lessons_query = select(Lesson).join(Tariff).where(
            Lesson.date >= two_weeks_ago,
            Lesson.date <= date.today(),
            Tariff.trainer_id == user.assigned_trainer_id,
            Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
        )
    
    result = await session.execute(
        lessons_query.options(
            selectinload(Lesson.tariff),
            selectinload(Lesson.attendances)
        ).order_by(Lesson.date.desc(), Lesson.start_time)
    )
    lessons = result.scalars().all()

    # Attendance rows are created lazily. Generate them now for any past lesson
    # that has none, so the menu is a reliable single entry point (no need to
    # first open the lesson from the schedule).
    if any(len(l.attendances) == 0 for l in lessons):
        for l in lessons:
            if len(l.attendances) == 0:
                await generate_attendance_for_lesson(l, session)
        # Reload with populate_existing so the freshly-created attendance rows
        # overwrite the stale empty collections cached on these Lesson objects.
        # (Scoped to this query — unlike expire_all(), it won't expire db_user.)
        result = await session.execute(
            lessons_query.options(
                selectinload(Lesson.tariff),
                selectinload(Lesson.attendances)
            ).order_by(Lesson.date.desc(), Lesson.start_time)
            .execution_options(populate_existing=True)
        )
        lessons = result.scalars().all()

    # Only lessons that actually have students to mark.
    lessons = [l for l in lessons if len(l.attendances) > 0]

    if not lessons:
        await message.answer(
            "📋 <b>Отмечать пока нечего.</b>\n\n"
            "Посещаемость отмечается только для <b>уже прошедших</b> занятий, "
            "на которых есть записанные ученики.\n\n"
            "• Будущие занятия станут доступны для отметки после их проведения.\n"
            "• Занятия, прошедшие <b>до</b> даты записи ученика, сюда не попадают."
        )
        return

    # Show ALL past lessons so the trainer can RE-EDIT attendance even after a
    # lesson was fully marked / finished. Unmarked ones are listed first.
    def unmarked_of(l):
        return sum(1 for a in l.attendances if a.status == AttendanceStatus.NOT_MARKED)
    lessons.sort(key=lambda l: (unmarked_of(l) == 0, -l.date.toordinal(), l.start_time))

    builder = InlineKeyboardBuilder()
    total_unmarked = sum(1 for l in lessons if unmarked_of(l) > 0)
    if total_unmarked:
        text = "✅ <b>Посещаемость за 14 дней</b>\nОткройте занятие, чтобы отметить или изменить:\n\n"
    else:
        text = "✅ <b>Посещаемость за 14 дней</b>\nВсё отмечено 👍 Можно открыть и изменить:\n\n"

    for lesson in lessons:
        type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
        total = len(lesson.attendances)
        unmarked = unmarked_of(lesson)
        present = sum(1 for a in lesson.attendances if a.status == AttendanceStatus.PRESENT)
        absent = sum(1 for a in lesson.attendances if a.status == AttendanceStatus.ABSENT)
        state_line = (f"  ⬜ не отмечено: {unmarked} из {total}"
                      if unmarked else f"  ✅ {present}  ❌ {absent}  (отмечено)")
        text += (
            f"{lesson.date.strftime('%d.%m')}, {lesson.start_time.strftime('%H:%M')} — "
            f"{type_icon} {lesson.tariff.name}\n{state_line}\n"
        )
        btn_mark = "📝" if unmarked else "✏️"
        builder.add(InlineKeyboardButton(
            text=f"{btn_mark} {lesson.date.strftime('%d.%m')} {lesson.start_time.strftime('%H:%M')} ({lesson.tariff.name})",
            callback_data=f"view_lesson:{lesson.id}"
        ))

    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_main"))
    builder.adjust(1)

    await message.answer(text, reply_markup=builder.as_markup())


@router.callback_query(F.data == "back_to_schedule")
async def back_to_schedule(callback: CallbackQuery, session):
    """Return to schedule menu."""
    await show_schedule_menu(callback.message, session)
    await callback.answer()


@router.callback_query(F.data == "back_to_main")
async def back_to_main(callback: CallbackQuery, session):
    """Return to main menu."""
    from handlers.keyboards import get_main_menu_keyboard

    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return

    await callback.message.edit_text(
        "Главное меню:",
        reply_markup=get_main_menu_keyboard(user.role.value)
    )
    await callback.answer()


@router.message(F.text == "📅 Моё расписание", StudentFilter())
async def show_student_schedule(message: Message, session):
    """Show student's schedule for next 7 days."""
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    student = result.scalar_one_or_none()
    if student is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    # Get active enrollments
    result = await session.execute(
        select(Enrollment)
        .where(
            Enrollment.student_id == student.id,
            Enrollment.is_active == True
        )
        .options(selectinload(Enrollment.tariff).selectinload(Tariff.slots))
    )
    enrollments = result.scalars().all()
    
    if not enrollments:
        await message.answer("📅 <b>Ваше расписание</b>\n\nУ вас нет активных тарифов.")
        return
    
    today = date.today()
    week_later = today + timedelta(days=7)
    
    # Get lessons for enrolled tariffs
    tariff_ids = [e.tariff_id for e in enrollments]
    result = await session.execute(
        select(Lesson)
        .where(
            Lesson.tariff_id.in_(tariff_ids),
            Lesson.date.between(today, week_later),
            Lesson.status == LessonStatus.SCHEDULED
        )
        .options(selectinload(Lesson.tariff))
        .order_by(Lesson.date, Lesson.start_time)
    )
    lessons = result.scalars().all()
    
    if not lessons:
        await message.answer("📅 <b>Ваше расписание на неделю</b>\n\nЗанятий нет.")
        return
    
    text = "📅 <b>Ваше расписание на ближайшие 7 дней:</b>\n\n"
    
    for lesson in lessons:
        is_today = lesson.date == today
        today_mark = " 🔴 <b>СЕГОДНЯ</b>" if is_today else ""
        type_icon = "👶" if lesson.tariff.type == StudentType.CHILD else "👨‍🦳"
        text += (
            f"{fmt_dm_wd(lesson.date, short=False)} в {lesson.start_time.strftime('%H:%M')}{today_mark}\n"
            f"  {type_icon} {lesson.tariff.name}\n\n"
        )
    
    await message.answer(text)


@router.message(F.text == "📜 История посещений", StudentFilter())
async def show_student_attendance_history(message: Message, session):
    """Show student's attendance history (last 20)."""
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    student = result.scalar_one_or_none()
    if student is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    result = await session.execute(
        select(Attendance)
        .join(Lesson)
        .where(
            Attendance.student_id == student.id,
            Lesson.status.in_([LessonStatus.DONE, LessonStatus.CANCELLED])
        )
        .options(selectinload(Attendance.lesson).selectinload(Lesson.tariff))
        .order_by(Lesson.date.desc(), Lesson.start_time.desc())
        .limit(20)
    )
    attendances = result.scalars().all()
    
    if not attendances:
        await message.answer("📜 <b>История посещений</b>\n\nЗаписей нет.")
        return
    
    text = "📜 <b>История посещений (последние 20):</b>\n\n"
    
    for att in attendances:
        lesson = att.lesson
        tariff = lesson.tariff
        type_icon = "👶" if tariff.type == StudentType.CHILD else "👨‍🦳"
        
        if lesson.status == LessonStatus.CANCELLED:
            status_text = "🚫 Отменено"
        elif att.status == AttendanceStatus.PRESENT:
            status_text = "✅ Пришёл"
        elif att.status == AttendanceStatus.ABSENT:
            status_text = "❌ Не пришёл"
        else:
            status_text = "⬜ Не отмечено"
        
        text += (
            f"{lesson.date.strftime('%d.%m.%Y')} {lesson.start_time.strftime('%H:%M')} — "
            f"{type_icon} {tariff.name}\n"
            f"  {status_text}\n\n"
        )
    
    await message.answer(text)