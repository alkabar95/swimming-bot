"""Finance handlers."""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select, func, and_
from sqlalchemy.orm import selectinload
from datetime import date, datetime, timedelta

from handlers.states import PaymentStates
from handlers.keyboards import get_student_list_keyboard
from handlers.filters import AssistantFilter, StudentFilter
from db_models.database import get_session
from db_models.models import (
    User, UserRole, UserStatus, Tariff, Enrollment, 
    Payment, StudentType
)
from config.settings import settings


router = Router(name="finance")


def calculate_debt_students(user_id: int, session):
    """Get students with debt (paid_until < today)."""
    pass  # Simplified - implement based on actual needs


@router.message(F.text == "💰 Финансы", AssistantFilter())
async def show_finance_menu(message: Message, session):
    """Show finance menu."""
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📊 Должники", callback_data="finance:debtors"))
    builder.add(InlineKeyboardButton(text="✅ Оплачено", callback_data="finance:paid"))
    builder.add(InlineKeyboardButton(text="👥 Все ученики", callback_data="finance:all"))
    builder.add(InlineKeyboardButton(text="➕ Отметить оплату", callback_data="finance:mark_payment"))
    builder.add(InlineKeyboardButton(text="🧾 История платежей", callback_data="finance:history"))
    builder.adjust(2)
    
    await message.answer(
        "💰 <b>Финансы</b>\n\nВыберите действие:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data == "finance:debtors", AssistantFilter())
async def show_debtors(callback: CallbackQuery, session):
    """Show list of debtors."""
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return

    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    
    # Get active enrollments with paid_until < today or NULL
    result = await session.execute(
        select(Enrollment)
        .join(User, User.id == Enrollment.student_id)
        .where(
            Enrollment.is_active == True,
            User.assigned_trainer_id == trainer_id,
            User.status == UserStatus.ACTIVE
        )
        .options(selectinload(Enrollment.student), selectinload(Enrollment.tariff))
    )
    enrollments = result.scalars().all()
    
    debtors = []
    today = date.today()
    
    for enroll in enrollments:
        if enroll.paid_until is None or enroll.paid_until < today:
            debtors.append(enroll)
    
    if not debtors:
        await callback.message.edit_text("✅ <b>Должников нет!</b> 👍")
        await callback.answer()
        return
    
    text = "⚠️ <b>Должники:</b>\n\n"
    builder = InlineKeyboardBuilder()
    
    for enroll in debtors[:10]:
        student = enroll.student
        tariff = enroll.tariff
        type_text = "👶" if tariff.type == StudentType.CHILD else "👨‍🦳"
        
        if enroll.paid_until:
            debt_since = enroll.paid_until.strftime("%d.%m.%Y")
            text += f"• {student.first_name} {student.last_name or ''} — долг с {debt_since} ({tariff.name}, {tariff.price // 100} ₽)\n"
        else:
            text += f"• {student.first_name} {student.last_name or ''} — долг (нет оплат) ({tariff.name}, {tariff.price // 100} ₽)\n"
        
        builder.add(InlineKeyboardButton(
            text=f"💵 {student.first_name} {student.last_name or ''}",
            callback_data=f"mark_payment:{student.id}"
        ))
    
    if len(debtors) > 10:
        text += f"\n... и ещё {len(debtors) - 10}\n"
    
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_finance"))
    builder.adjust(1)
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "finance:paid", AssistantFilter())
async def show_paid(callback: CallbackQuery, session):
    """Show students with active payment."""
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return

    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    
    result = await session.execute(
        select(Enrollment)
        .join(User, User.id == Enrollment.student_id)
        .where(
            Enrollment.is_active == True,
            User.assigned_trainer_id == trainer_id,
            User.status == UserStatus.ACTIVE
        )
        .options(selectinload(Enrollment.student), selectinload(Enrollment.tariff))
    )
    enrollments = result.scalars().all()
    
    today = date.today()
    paid_students = [e for e in enrollments if e.paid_until and e.paid_until >= today]
    
    if not paid_students:
        await callback.message.edit_text("📊 <b>Оплаченных учеников нет</b>")
        await callback.answer()
        return
    
    text = "✅ <b>Оплачено:</b>\n\n"
    for enroll in paid_students:
        student = enroll.student
        tariff = enroll.tariff
        type_text = "👶" if tariff.type == StudentType.CHILD else "👨‍🦳"
        days_left = (enroll.paid_until - today).days
        text += (
            f"• {student.first_name} {student.last_name or ''} — до {enroll.paid_until.strftime('%d.%m.%Y')} "
            f"({days_left} дн, {tariff.name})\n"
        )
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_finance"))
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "finance:all", AssistantFilter())
async def show_all_students_finance(callback: CallbackQuery, session):
    """Show all students with financial status."""
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return

    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    
    result = await session.execute(
        select(User)
        .where(
            User.assigned_trainer_id == trainer_id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE
        )
        .options(selectinload(User.enrollments).selectinload(Enrollment.tariff))
    )
    students = result.scalars().all()
    
    if not students:
        await callback.message.edit_text("👥 <b>Учеников нет</b>")
        await callback.answer()
        return
    
    today = date.today()
    text = "👥 <b>Все ученики (финансовый статус):</b>\n\n"
    
    for student in students:
        active_enroll = None
        for enroll in student.enrollments:
            if enroll.is_active:
                active_enroll = enroll
                break
        
        if not active_enroll:
            text += f"• {student.first_name} {student.last_name or ''} — нет тарифа\n"
            continue
        
        tariff = active_enroll.tariff
        if active_enroll.paid_until is None or active_enroll.paid_until < today:
            if active_enroll.paid_until:
                status = f"❌ Долг с {active_enroll.paid_until.strftime('%d.%m')}"
            else:
                status = "❌ Долг (нет оплат)"
        else:
            days_left = (active_enroll.paid_until - today).days
            status = f"✅ До {active_enroll.paid_until.strftime('%d.%m')} ({days_left} дн)"
        
        type_text = "👶" if tariff.type == StudentType.CHILD else "👨‍🦳"
        text += f"• {student.first_name} {student.last_name or ''} — {status} {type_text}\n"
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_finance"))
    
    await callback.message.edit_text(text, reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "finance:mark_payment", AssistantFilter())
async def mark_payment_start(callback: CallbackQuery, state: FSMContext, session):
    """Start payment marking."""
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return

    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    
    result = await session.execute(
        select(User)
        .where(
            User.assigned_trainer_id == trainer_id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE
        )
    )
    students = result.scalars().all()
    
    if not students:
        await callback.message.edit_text("👥 <b>Учеников нет</b>")
        await callback.answer()
        return
    
    student_list = [
        {"id": s.id, "first_name": s.first_name, "last_name": s.last_name or ""}
        for s in students
    ]
    
    await callback.message.edit_text(
        "💵 <b>Отметить оплату</b>\n\nВыберите ученика:",
        reply_markup=get_student_list_keyboard(student_list, "select_payment_student")
    )
    await state.set_state(PaymentStates.select_student)
    await callback.answer()


@router.callback_query(F.data.startswith("select_payment_student:"), PaymentStates.select_student)
async def select_payment_student(callback: CallbackQuery, state: FSMContext, session):
    """Select student for payment."""
    student_id = int(callback.data.split(":")[1])

    result = await session.execute(
        select(User).options(selectinload(User.enrollments).selectinload(Enrollment.tariff))
        .where(User.id == student_id)
    )
    student = result.scalar_one_or_none()
    if student is None:
        await callback.answer("Ученик не найден", show_alert=True)
        await state.clear()
        return
    active_enroll = None
    for enroll in student.enrollments:
        if enroll.is_active:
            active_enroll = enroll
            break
    
    if not active_enroll:
        await callback.message.edit_text("❌ У ученика нет активного тарифа")
        await state.clear()
        await callback.answer()
        return
    
    tariff = active_enroll.tariff
    today = date.today()
    
    # Calculate default period
    if active_enroll.paid_until and active_enroll.paid_until >= today:
        period_start = active_enroll.paid_until + timedelta(days=1)
    else:
        period_start = today
    
    period_end = period_start + timedelta(days=tariff.period_days - 1)
    default_amount = tariff.price
    
    await state.update_data(
        student_id=student_id,
        student_name=f"{student.first_name} {student.last_name or ''}",
        enrollment_id=active_enroll.id,
        tariff_id=tariff.id,
        tariff_name=tariff.name,
        period_days=tariff.period_days,
        period_start=period_start,
        period_end=period_end,
        amount=default_amount
    )
    
    await callback.message.edit_text(
        f"💵 <b>Отметить оплату</b>\n\n"
        f"Ученик: {student.first_name} {student.last_name or ''}\n"
        f"Тариф: {tariff.name}\n"
        f"Цена: {default_amount // 100} ₽\n\n"
        f"Период: {period_start.strftime('%d.%m.%Y')} - {period_end.strftime('%d.%m.%Y')}\n\n"
        f"Подтвердить сумму ({default_amount // 100} ₽)?"
    )
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text=f"✅ {default_amount // 100} ₽", callback_data="confirm_amount:default"))
    builder.add(InlineKeyboardButton(text="✏️ Ввести другую сумму", callback_data="confirm_amount:custom"))
    builder.add(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_payment"))
    builder.adjust(1)
    
    await callback.message.edit_reply_markup(reply_markup=builder.as_markup())
    await state.set_state(PaymentStates.confirm_amount)
    await callback.answer()


@router.callback_query(F.data.startswith("confirm_amount:"), PaymentStates.confirm_amount)
async def confirm_amount(callback: CallbackQuery, state: FSMContext, session):
    """Confirm payment amount."""
    action = callback.data.split(":")[1]
    
    if action == "custom":
        await callback.message.edit_text(
            "Введите сумму в рублях:"
        )
        # Would need a state for custom amount
        await callback.answer()
        return
    
    data = await state.get_data()
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Сохранить", callback_data="save_payment"))
    builder.add(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_payment"))
    builder.adjust(2)
    
    await callback.message.edit_text(
        f"💵 <b>Подтверждение оплаты</b>\n\n"
        f"Ученик: {data['student_name']}\n"
        f"Тариф: {data['tariff_name']}\n"
        f"Сумма: {data['amount'] // 100} ₽\n"
        f"Период: {data['period_start'].strftime('%d.%m.%Y')} - {data['period_end'].strftime('%d.%m.%Y')}\n\n"
        f"Сохранить?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(PaymentStates.confirm)


async def _find_overlapping_payment(session, data):
    """Return an existing Payment whose period overlaps the new one (same
    student+tariff), else None. Two periods overlap when each starts on or
    before the other one ends."""
    result = await session.execute(
        select(Payment).where(
            Payment.student_id == data["student_id"],
            Payment.tariff_id == data["tariff_id"],
        )
    )
    ns, ne = data["period_start"], data["period_end"]
    for p in result.scalars().all():
        if p.period_start <= ne and ns <= p.period_end:
            return p
    return None


async def _apply_payment(session, data, db_user):
    """Create the Payment row and extend the enrollment's paid_until. Returns
    the enrollment (or None if it vanished)."""
    payment = Payment(
        student_id=data["student_id"],
        tariff_id=data["tariff_id"],
        enrollment_id=data["enrollment_id"],
        amount=data["amount"],
        period_start=data["period_start"],
        period_end=data["period_end"],
        paid_at=datetime.now(),
        marked_by_user_id=db_user.id,
        note="Отмечено тренером",
    )
    session.add(payment)
    result = await session.execute(
        select(Enrollment).where(Enrollment.id == data["enrollment_id"])
    )
    enrollment = result.scalar_one_or_none()
    if enrollment is not None:
        today = date.today()
        if enrollment.paid_until is None or enrollment.paid_until < today:
            enrollment.paid_until = data["period_end"]
        else:
            enrollment.paid_until = enrollment.paid_until + timedelta(days=data["period_days"])
    await session.commit()
    return enrollment


async def _finish_payment(callback, state, data, enrollment):
    await state.clear()
    paid_txt = enrollment.paid_until.strftime("%d.%m.%Y") if enrollment and enrollment.paid_until else "—"
    await callback.message.edit_text(
        f"✅ <b>Оплата сохранена!</b>\n\n"
        f"Ученик: {data['student_name']}\n"
        f"Оплачено до: {paid_txt}"
    )
    await callback.answer()


@router.callback_query(F.data == "save_payment", PaymentStates.confirm)
async def save_payment(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Save payment record — but guard against double-charging a period that is
    already covered by an existing payment (the classic 'edit date back then
    re-mark paid' that doubled the revenue)."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    data = await state.get_data()

    dup = await _find_overlapping_payment(session, data)
    if dup is not None:
        builder = InlineKeyboardBuilder()
        builder.add(InlineKeyboardButton(text="⚠️ Всё равно добавить", callback_data="save_payment_force"))
        builder.add(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_payment"))
        builder.adjust(1)
        await callback.message.edit_text(
            f"⚠️ <b>Этот период уже оплачен</b>\n\n"
            f"Уже есть платёж от {dup.paid_at.strftime('%d.%m.%Y')} на {dup.amount // 100} ₽ "
            f"за период {dup.period_start.strftime('%d.%m.%Y')} – {dup.period_end.strftime('%d.%m.%Y')}.\n\n"
            f"Если добавить ещё раз — сумма попадёт в доход <b>повторно</b>.\n\n"
            f"ℹ️ Чтобы просто поправить дату «оплачено до» без нового платежа, "
            f"используйте «✏️ Изменить данные → 💳 Дата оплаты».",
            reply_markup=builder.as_markup(),
        )
        await callback.answer()
        return

    enrollment = await _apply_payment(session, data, db_user)
    await _finish_payment(callback, state, data, enrollment)


@router.callback_query(F.data == "save_payment_force", PaymentStates.confirm)
async def save_payment_force(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Confirmed override: record the payment even though the period overlaps."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    data = await state.get_data()
    enrollment = await _apply_payment(session, data, db_user)
    await _finish_payment(callback, state, data, enrollment)


@router.callback_query(F.data == "cancel_payment", PaymentStates.select_student)
@router.callback_query(F.data == "cancel_payment", PaymentStates.confirm_amount)
@router.callback_query(F.data == "cancel_payment", PaymentStates.confirm)
async def cancel_payment(callback: CallbackQuery, state: FSMContext):
    """Cancel payment marking."""
    await state.clear()
    await callback.message.edit_text("❌ Отметка оплаты отменена")
    await callback.answer()


@router.callback_query(F.data == "back_to_finance")
async def back_to_finance(callback: CallbackQuery, session):
    """Return to finance menu."""
    result = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    await callback.message.delete()
    await show_finance_menu(callback.message, session)
    await callback.answer()


@router.message(F.text == "💰 Мой статус оплаты", StudentFilter())
async def show_student_payment_status(message: Message, session):
    """Show student's payment status."""
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    student = result.scalar_one_or_none()
    if student is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    
    result = await session.execute(
        select(Enrollment)
        .where(Enrollment.student_id == student.id, Enrollment.is_active == True)
        .options(selectinload(Enrollment.tariff))
    )
    enrollments = result.scalars().all()

    if not enrollments:
        await message.answer("❌ У вас нет активного тарифа.")
        return

    today = date.today()
    text = "💰 <b>Ваш статус оплаты</b>\n"

    for enrollment in enrollments:
        tariff = enrollment.tariff
        icon = '👶' if tariff.type == StudentType.CHILD else '👨‍🦳'
        text += f"\n<b>Тариф: {tariff.name}</b> ({icon})\n"

        if enrollment.paid_until is None:
            text += "Статус: ❌ <b>Долг (оплата не найдена)</b>\n"
        elif enrollment.paid_until < today:
            debt_days = (today - enrollment.paid_until).days
            text += f"Статус: ❌ <b>Долг с {enrollment.paid_until.strftime('%d.%m.%Y')}</b> ({debt_days} дн)\n"
        else:
            days_left = (enrollment.paid_until - today).days
            text += f"Оплачено до: {enrollment.paid_until.strftime('%d.%m.%Y')}\n"
            text += f"Статус: ✅ <b>Оплачено</b> (осталось {days_left} дней)\n"

        text += f"Сумма тарифа: {tariff.price // 100} ₽ / {tariff.period_days} дней\n"

    await message.answer(text)


async def _render_payment_history(callback, session, student_id, is_trainer):
    """Show a student's payment history with per-row delete (trainer only)."""
    student = (await session.execute(
        select(User).where(User.id == student_id)
    )).scalar_one_or_none()
    if student is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    payments = (await session.execute(
        select(Payment).where(Payment.student_id == student_id)
        .options(selectinload(Payment.tariff))
        .order_by(Payment.paid_at.desc())
    )).scalars().all()

    name = f"{student.first_name} {student.last_name or ''}".strip()
    builder = InlineKeyboardBuilder()
    if not payments:
        text = f"🧾 <b>Платежи: {name}</b>\n\nПлатежей пока нет."
    else:
        total = sum(p.amount for p in payments)
        text = f"🧾 <b>Платежи: {name}</b>\nВсего записей: {len(payments)} на {total // 100} ₽\n\n"
        for p in payments:
            tname = p.tariff.name if p.tariff else "—"
            text += (
                f"• {p.paid_at.strftime('%d.%m.%Y')} — {p.amount // 100} ₽ "
                f"({tname}: {p.period_start.strftime('%d.%m.%y')}–{p.period_end.strftime('%d.%m.%y')})\n"
            )
            if is_trainer:
                builder.add(InlineKeyboardButton(
                    text=f"🗑 удалить платёж от {p.paid_at.strftime('%d.%m.%Y')} ({p.amount // 100} ₽)",
                    callback_data=f"pay_del:{p.id}",
                ))
        if is_trainer:
            text += "\n<i>Удаление платежа убирает его сумму из дохода.</i>"
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_finance"))
    builder.adjust(1)
    await callback.message.edit_text(text, reply_markup=builder.as_markup())


@router.callback_query(F.data == "finance:history", AssistantFilter())
async def payment_history_pick(callback: CallbackQuery, session):
    """Pick a student to view their payment history."""
    user = (await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )).scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    trainer_id = user.id if user.role == UserRole.TRAINER else user.assigned_trainer_id
    students = (await session.execute(
        select(User).where(
            User.assigned_trainer_id == trainer_id,
            User.role == UserRole.STUDENT,
            User.status == UserStatus.ACTIVE,
        )
    )).scalars().all()
    if not students:
        await callback.message.edit_text("👥 <b>Учеников нет</b>")
        await callback.answer()
        return
    student_list = [
        {"id": s.id, "first_name": s.first_name, "last_name": s.last_name or ""}
        for s in students
    ]
    await callback.message.edit_text(
        "🧾 <b>История платежей</b>\n\nВыберите ученика:",
        reply_markup=get_student_list_keyboard(student_list, "payhist_student"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("payhist_student:"), AssistantFilter())
async def payment_history_show(callback: CallbackQuery, session):
    user = (await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )).scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    student_id = int(callback.data.split(":")[1])
    await _render_payment_history(callback, session, student_id, user.role == UserRole.TRAINER)
    await callback.answer()


@router.callback_query(F.data.startswith("pay_del:"), AssistantFilter())
async def payment_delete(callback: CallbackQuery, session):
    """Delete one payment (trainer only). Revenue self-corrects since it is the
    sum of Payment rows."""
    user = (await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )).scalar_one_or_none()
    if user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    if user.role != UserRole.TRAINER:
        await callback.answer("Удалять платежи может только тренер", show_alert=True)
        return
    payment_id = int(callback.data.split(":")[1])
    payment = (await session.execute(
        select(Payment).where(Payment.id == payment_id)
    )).scalar_one_or_none()
    if payment is None:
        await callback.answer("Платёж не найден", show_alert=True)
        return
    student_id = payment.student_id
    await session.delete(payment)
    await session.commit()
    await _render_payment_history(callback, session, student_id, True)
    await callback.answer("Платёж удалён")


# Missing import
from aiogram.utils.keyboard import InlineKeyboardBuilder