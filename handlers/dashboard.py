"""Dashboard handlers."""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select, func, and_
from sqlalchemy.orm import selectinload
from datetime import date, datetime, timedelta

from handlers.keyboards import get_main_menu_keyboard
from handlers.filters import AssistantFilter, StudentFilter
from db_models.database import get_session
from db_models.models import (
    User, UserRole, UserStatus, StudentType, Tariff, Enrollment, 
    Lesson, LessonStatus, Attendance, AttendanceStatus, Payment
)
from config.settings import settings


router = Router(name="dashboard")


@router.message(F.text == "📊 Dashboard", AssistantFilter())
async def show_dashboard(message: Message, session, telegram_id: int = None):
    """Show dashboard with statistics."""
    if telegram_id is None:
        telegram_id = message.from_user.id
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    
    today = date.today()
    
    # Active students count
    result = await session.execute(
        select(func.count(User.id)).where(
            User.assigned_trainer_id == trainer_id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE
        )
    )
    active_students = result.scalar() or 0
    
    # Students by type
    result = await session.execute(
        select(User).where(
            User.assigned_trainer_id == trainer_id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE
        )
    )
    students = result.scalars().all()
    child_count = sum(1 for s in students if s.student_type == StudentType.CHILD)
    adult_count = sum(1 for s in students if s.student_type == StudentType.ADULT)
    
    # Today's lessons
    result = await session.execute(
        select(Lesson)
        .join(Tariff)
        .where(
            Lesson.date == today,
            Tariff.trainer_id == trainer_id,
            Lesson.status == LessonStatus.SCHEDULED
        )
    )
    today_lessons = result.scalars().all()
    today_count = len(today_lessons)
    marked_count = 0
    
    for lesson in today_lessons:
        result = await session.execute(
            select(Attendance).where(
                Attendance.lesson_id == lesson.id,
                Attendance.status != AttendanceStatus.NOT_MARKED
            )
        )
        marked = len(result.scalars().all())
        marked_count += marked
    
    # Unmarked past lessons (last 14 days)
    two_weeks_ago = today - timedelta(days=14)
    result = await session.execute(
        select(Lesson)
        .join(Tariff)
        .where(
            Lesson.date >= two_weeks_ago,
            Lesson.date < today,
            Tariff.trainer_id == trainer_id,
            Lesson.status.in_([LessonStatus.SCHEDULED, LessonStatus.DONE])
        )
        .options(selectinload(Lesson.attendances))
    )
    past_lessons = result.scalars().all()
    
    unmarked_total = 0
    for lesson in past_lessons:
        unmarked_count = sum(1 for a in lesson.attendances if a.status == AttendanceStatus.NOT_MARKED)
        unmarked_total += unmarked_count
    
    # Payments this month
    month_start = today.replace(day=1)
    result = await session.execute(
        select(func.sum(Payment.amount)).where(
            Payment.student_id.in_([s.id for s in students]),
            Payment.paid_at >= month_start
        )
    )
    month_payments = (result.scalar() or 0) // 100
    
    # Debtors count
    result = await session.execute(
        select(Enrollment)
        .join(User, User.id == Enrollment.student_id)
        .where(
            Enrollment.is_active == True,
            User.assigned_trainer_id == trainer_id,
            User.status == UserStatus.ACTIVE
        )
        .options(selectinload(Enrollment.student))
    )
    enrollments = result.scalars().all()
    
    debtors = []
    for enroll in enrollments:
        if enroll.paid_until is None or enroll.paid_until < today:
            debtors.append(enroll.student)
    
    # Pending approvals (only for trainer)
    pending_students = 0
    pending_assistants = 0
    if user.role == UserRole.TRAINER:
        result = await session.execute(
            select(func.count(User.id)).where(
                User.assigned_trainer_id == trainer_id,
                User.role == UserRole.STUDENT,
                User.status == UserStatus.PENDING
            )
        )
        pending_students = result.scalar() or 0
        
        result = await session.execute(
            select(func.count(User.id)).where(
                User.assigned_trainer_id == trainer_id,
                User.role == UserRole.ASSISTANT,
                User.status == UserStatus.PENDING
            )
        )
        pending_assistants = result.scalar() or 0
    
    # Build dashboard text
    text = (
        "📊 <b>Dashboard</b>\n\n"
        f"👥 <b>Активных учеников:</b> {active_students} (👶 {child_count}, 👨‍🦳 {adult_count})\n"
        f"📅 <b>Занятий сегодня:</b> {today_count}, отмечено: {marked_count}\n"
    )
    
    if unmarked_total > 0:
        text += f"⚠️ <b>Не отмечено за 14 дней:</b> {unmarked_total}\n"
    
    text += f"💰 <b>Оплаты за месяц:</b> {month_payments} ₽\n"
    text += f"⚠️ <b>Должников:</b> {len(debtors)}\n"
    
    if user.role == UserRole.TRAINER:
        text += f"📋 <b>Заявок на подтверждение:</b> {pending_students} учеников, {pending_assistants} помощников\n"
    
    # Build inline buttons
    builder = InlineKeyboardBuilder()
    
    if unmarked_total > 0:
        builder.add(InlineKeyboardButton(text="📝 Отметить неотмеченные", callback_data="go_attendance"))
    
    if debtors:
        builder.add(InlineKeyboardButton(text="👥 Показать всех должников", callback_data="finance:debtors"))
    
    if pending_students > 0 or pending_assistants > 0:
        builder.add(InlineKeyboardButton(text="📋 Разобрать заявки", callback_data="users:pending"))
    
    builder.add(InlineKeyboardButton(text="🔄 Обновить", callback_data="dashboard_refresh"))
    builder.adjust(1)
    
    await message.answer(text, reply_markup=builder.as_markup())


@router.callback_query(F.data == "go_attendance")
async def go_to_attendance(callback: CallbackQuery, session, db_user=None):
    """Redirect to attendance menu."""
    from handlers.schedule import show_attendance_menu
    await callback.message.delete()
    await show_attendance_menu(callback.message, session, db_user=db_user)
    await callback.answer()


@router.callback_query(F.data == "dashboard_refresh")
async def refresh_dashboard(callback: CallbackQuery, session):
    """Refresh dashboard."""
    await callback.message.delete()
    await show_dashboard(callback.message, session, telegram_id=callback.from_user.id)
    await callback.answer("Обновлено!")


@router.message(F.text == "❓ Помощь", AssistantFilter())
async def show_help_dashboard(message: Message, session):
    """Show help for assistants/trainers."""
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    if user.role == UserRole.TRAINER:
        await message.answer(
            "🤖 <b>Справка для тренера</b>\n\n"
            "📊 <b>Dashboard</b> — общая статистика\n"
            "📅 <b>Расписание</b> — просмотр и управление занятиями\n"
            "✅ <b>Посещаемость</b> — отметка пришедших/не пришедших\n"
            "💰 <b>Финансы</b> — должники, оплаты, статус учеников\n"
            "⚙️ <b>Тарифы</b> — создание и редактирование тарифов\n"
            "👥 <b>Пользователи</b> — подтверждение заявок, управление ролями\n"
            "🔔 <b>Уведомления</b> — настройка напоминаний\n\n"
            "/cancel — прервать текущее действие"
        )
    elif user.role == UserRole.ASSISTANT:
        await message.answer(
            "🤖 <b>Справка для помощника</b>\n\n"
            "📊 <b>Dashboard</b> — статистика по вашим группам\n"
            "📅 <b>Расписание</b> — просмотр занятий\n"
            "✅ <b>Посещаемость</b> — отметка посещаемости\n"
            "💰 <b>Финансы</b> — просмотр должников, отметка оплат\n\n"
            "/cancel — прервать текущее действие"
        )
    else:
        await message.answer(
            "🤖 <b>Справка для ученика</b>\n\n"
            "📅 <b>Моё расписание</b> — ближайшие занятия\n"
            "💰 <b>Мой статус оплаты</b> — до какой даты оплачено\n"
            "📜 <b>История посещений</b> — последние 20 занятий\n\n"
            "/cancel — прервать текущее действие"
        )