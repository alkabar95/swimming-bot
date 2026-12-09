"""Tariff management handlers (trainer only)."""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from handlers.states import TariffStates
from handlers.keyboards import get_tariff_keyboard, get_weekdays_keyboard
from handlers.filters import TrainerFilter
from db_models.database import get_session
from db_models.models import User, UserRole, UserStatus, Tariff, TariffSlot, StudentType
from config.settings import settings


router = Router(name="tariffs")


@router.message(F.text == "⚙️ Тарифы", TrainerFilter())
async def show_tariffs(message: Message, session, db_user=None):
    """Show list of tariffs."""
    if db_user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    result = await session.execute(
        select(Tariff)
        .where(Tariff.trainer_id == db_user.id)
        .options(selectinload(Tariff.slots))
        .order_by(Tariff.is_active.desc(), Tariff.created_at.desc())
    )
    tariffs = result.scalars().all()
    
    if not tariffs:
        await message.answer(
            "📋 <b>Тарифы не созданы</b>\n\n"
            "Нажмите кнопку ниже, чтобы создать первый тариф.",
            reply_markup=get_tariff_keyboard([])
        )
        return
    
    tariff_list = []
    for t in tariffs:
        type_text = "👶" if t.type == StudentType.CHILD else "👨‍🦳"
        status = "✅" if t.is_active else "⏸"
        slots_info = ", ".join([
            f"{weekday_name(s.weekday)} {s.start_time.strftime('%H:%M')}"
            for s in t.slots
        ])
        
        tariff_list.append({
            "id": t.id,
            "name": t.name,
            "type": t.type.value,
            "price": t.price,
            "period_days": t.period_days
        })
    
    await message.answer(
        "⚙️ <b>Управление тарифами</b>\n\n"
        "Нажмите на тариф для просмотра/редактирования:",
        reply_markup=get_tariff_keyboard(tariff_list)
    )


@router.callback_query(F.data == "create_tariff", TrainerFilter())
async def create_tariff_start(callback: CallbackQuery, state: FSMContext):
    """Start tariff creation."""
    await state.clear()
    await state.update_data(editing=False)
    
    await callback.message.edit_text(
        "➕ <b>Создание тарифа</b>\n\n"
        "Шаг 1 из 7: Введите <b>название тарифа</b>:"
    )
    await state.set_state(TariffStates.name)
    await callback.answer()


@router.callback_query(F.data.startswith("tariff:"), TrainerFilter())
async def tariff_detail(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Show tariff detail with edit/disable options."""
    tariff_id = int(callback.data.split(":")[1])
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    
    result = await session.execute(
        select(Tariff)
        .where(Tariff.id == tariff_id, Tariff.trainer_id == db_user.id)
        .options(selectinload(Tariff.slots))
    )
    tariff = result.scalar_one_or_none()
    
    if not tariff:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    
    if state is not None:
        await state.update_data(tariff_id=tariff_id, editing=True)
    
    type_text = "👶 Детский" if tariff.type == StudentType.CHILD else "👨‍🦳 Взрослый"
    slots_text = "\n".join([
        f"  {weekday_name(s.weekday)} {s.start_time.strftime('%H:%M')} ({s.duration_min} мин)"
        for s in tariff.slots
    ]) or "  нет слотов"
    
    status_text = "Активен ✅" if tariff.is_active else "Отключен ⏸"
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✏️ Редактировать", callback_data=f"edit_tariff:{tariff_id}"))
    builder.add(InlineKeyboardButton(
        text="⏸ Отключить" if tariff.is_active else "✅ Включить", 
        callback_data=f"toggle_tariff:{tariff_id}"
    ))
    builder.add(InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_tariff:{tariff_id}"))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back_to_tariffs"))
    builder.adjust(2)
    
    await callback.message.edit_text(
        f"⚙️ <b>Тариф: {tariff.name}</b>\n\n"
        f"Тип: {type_text}\n"
        f"Цена: {tariff.price // 100} ₽ / {tariff.period_days} дней\n"
        f"Напоминание за: {tariff.reminder_days_before} дней\n"
        f"Статус: {status_text}\n\n"
        f"📅 <b>Слоты:</b>\n{slots_text}",
        reply_markup=builder.as_markup()
    )
    await callback.answer()


@router.callback_query(F.data.startswith("edit_tariff:"), TrainerFilter())
async def edit_tariff(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Start tariff editing."""
    tariff_id = int(callback.data.split(":")[1])
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    
    result = await session.execute(
        select(Tariff)
        .where(Tariff.id == tariff_id, Tariff.trainer_id == db_user.id)
        .options(selectinload(Tariff.slots))
    )
    tariff = result.scalar_one_or_none()
    
    if not tariff:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    
    await state.update_data(
        tariff_id=tariff_id,
        editing=True,
        name=tariff.name,
        type=tariff.type,
        price=tariff.price,
        period_days=tariff.period_days,
        reminder_days=tariff.reminder_days_before,
        weekdays=[s.weekday for s in tariff.slots],
        time_slots=[{"weekday": s.weekday, "time": s.start_time, "duration": s.duration_min} for s in tariff.slots]
    )
    
    await callback.message.edit_text(
        f"✏️ <b>Редактирование тарифа: {tariff.name}</b>\n\n"
        f"Шаг 1 из 7: Введите <b>название тарифа</b> (текущее: {tariff.name}):"
    )
    await state.set_state(TariffStates.name)
    await callback.answer()


@router.message(TariffStates.name)
async def process_tariff_name(message: Message, state: FSMContext):
    """Process tariff name."""
    name = message.text.strip()
    if len(name) < 2 or len(name) > 100:
        await message.answer("❌ Название должно быть от 2 до 100 символов")
        return
    
    await state.update_data(name=name)
    
    await message.answer(
        "Шаг 2 из 7: Выберите <b>тип тарифа</b>:",
        reply_markup=get_student_type_keyboard()
    )
    await state.set_state(TariffStates.type)


@router.callback_query(F.data.startswith("student_type:"), TariffStates.type)
async def process_tariff_type(callback: CallbackQuery, state: FSMContext):
    """Process tariff type."""
    student_type = callback.data.split(":")[1]
    await state.update_data(type=StudentType(student_type))
    
    await callback.message.edit_text(
        "Шаг 3 из 7: Введите <b>цена</b> в рублях (целое число):"
    )
    await state.set_state(TariffStates.price)
    await callback.answer()


@router.message(TariffStates.price)
async def process_tariff_price(message: Message, state: FSMContext):
    """Process tariff price."""
    try:
        price = int(message.text.strip()) * 100  # Store in kopecks
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите корректную цену (целое число больше 0)")
        return
    
    await state.update_data(price=price)
    
    data = await state.get_data()
    current_period = data.get("period_days", 30)
    
    await message.answer(
        f"Шаг 4 из 7: Введите <b>период оплаты в днях</b> (текущий: {current_period}):"
    )
    await state.set_state(TariffStates.period_days)


@router.message(TariffStates.period_days)
async def process_tariff_period(message: Message, state: FSMContext):
    """Process tariff period."""
    try:
        period = int(message.text.strip())
        if period < 1 or period > 365:
            raise ValueError
    except ValueError:
        await message.answer("❌ Период должен быть от 1 до 365 дней")
        return
    
    await state.update_data(period_days=period)
    
    data = await state.get_data()
    current_reminder = data.get("reminder_days", 3)
    
    await message.answer(
        f"Шаг 5 из 7: За <b>сколько дней напоминать</b> об оплате (текущее: {current_reminder}):"
    )
    await state.set_state(TariffStates.reminder_days)


@router.message(TariffStates.reminder_days)
async def process_tariff_reminder(message: Message, state: FSMContext):
    """Process reminder days."""
    try:
        reminder = int(message.text.strip())
        if reminder < 0 or reminder > 30:
            raise ValueError
    except ValueError:
        await message.answer("❌ Значение должно быть от 0 до 30")
        return
    
    await state.update_data(reminder_days=reminder)
    
    data = await state.get_data()
    selected = data.get("weekdays", [])
    
    await message.answer(
        f"Шаг 6 из 7: Выберите <b>дни недели</b> для занятий\n"
        f"Выбрано: {', '.join([weekday_name(d) for d in selected]) if selected else 'ничего'}",
        reply_markup=get_weekdays_keyboard(selected)
    )
    await state.set_state(TariffStates.weekdays)


@router.callback_query(F.data.startswith("weekday:"), TariffStates.weekdays)
async def process_weekday(callback: CallbackQuery, state: FSMContext):
    """Toggle weekday selection."""
    weekday = int(callback.data.split(":")[1])
    data = await state.get_data()
    selected = data.get("weekdays", [])
    
    if weekday in selected:
        selected.remove(weekday)
    else:
        selected.append(weekday)
    
    await state.update_data(weekdays=selected)
    
    await callback.message.edit_reply_markup(
        reply_markup=get_weekdays_keyboard(selected)
    )
    await callback.answer()


@router.callback_query(F.data == "weekdays_done", TariffStates.weekdays)
async def weekdays_done(callback: CallbackQuery, state: FSMContext):
    """Finish weekday selection, start time slots."""
    data = await state.get_data()
    selected = data.get("weekdays", [])
    
    if not selected:
        await callback.answer("❌ Выберите хотя бы один день недели", show_alert=True)
        return
    
    # Start time slot entry for first selected weekday
    await state.update_data(current_weekday_idx=0, time_slots=[])
    await process_next_weekday_slot(callback.message, state)
    await callback.answer()


async def process_next_weekday_slot(message: Message, state: FSMContext):
    """Process time slots for current weekday."""
    data = await state.get_data()
    weekdays = data.get("weekdays", [])
    idx = data.get("current_weekday_idx", 0)
    time_slots = data.get("time_slots", [])
    
    if idx >= len(weekdays):
        # All weekdays done, show confirmation
        await show_tariff_confirmation(message, state)
        return
    
    weekday = weekdays[idx]
    await message.answer(
        f"Шаг 7 из 7: Введите <b>время занятия</b> для {weekday_name(weekday)} "
        f"в формате <b>ЧЧ:ММ</b> (например: 18:00):"
    )
    await state.set_state(TariffStates.time_slots)


@router.message(TariffStates.time_slots)
async def process_time_slot(message: Message, state: FSMContext):
    """Process time slot entry."""
    from datetime import time
    
    try:
        time_str = message.text.strip()
        slot_time = time.fromisoformat(time_str)
    except ValueError:
        await message.answer("❌ Неверный формат времени. Используйте ЧЧ:ММ (например: 18:00)")
        return
    
    data = await state.get_data()
    time_slots = data.get("time_slots", [])
    weekdays = data.get("weekdays", [])
    idx = data.get("current_weekday_idx", 0)
    weekday = weekdays[idx]
    
    time_slots.append({
        "weekday": weekday,
        "time": slot_time,
        "duration": 60  # default 60 min
    })
    
    await state.update_data(time_slots=time_slots)
    
    # Ask if more slots for this weekday
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="➕ Добавить еще для этого дня", callback_data="add_more_slot"))
    builder.add(InlineKeyboardButton(text="➡️ К следующему дню", callback_data="next_weekday"))
    builder.adjust(1)
    
    await message.answer(
        f"✅ Добавлено: {weekday_name(weekday)} {slot_time.strftime('%H:%M')}\n"
        "Добавить еще слот для этого дня или перейти к следующему?",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data == "add_more_slot", TariffStates.time_slots)
async def add_more_slot(callback: CallbackQuery, state: FSMContext):
    """Add another slot for current weekday."""
    data = await state.get_data()
    weekdays = data.get("weekdays", [])
    idx = data.get("current_weekday_idx", 0)
    weekday = weekdays[idx]
    
    await callback.message.edit_text(
        f"Введите <b>время</b> для еще одного занятия в {weekday_name(weekday)} "
        f"(формат ЧЧ:ММ):"
    )
    await callback.answer()


@router.callback_query(F.data == "next_weekday", TariffStates.time_slots)
async def next_weekday(callback: CallbackQuery, state: FSMContext):
    """Move to next weekday."""
    data = await state.get_data()
    idx = data.get("current_weekday_idx", 0)
    await state.update_data(current_weekday_idx=idx + 1)
    await process_next_weekday_slot(callback.message, state)
    await callback.answer()


async def show_tariff_confirmation(message: Message, state: FSMContext):
    """Show tariff confirmation before saving."""
    data = await state.get_data()
    
    type_text = "👶 Детский" if data["type"] == StudentType.CHILD else "👨‍🦳 Взрослый"
    slots_text = "\n".join([
        f"  {weekday_name(s['weekday'])} {s['time'].strftime('%H:%M')}"
        for s in data["time_slots"]
    ])
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Сохранить", callback_data="save_tariff"))
    builder.add(InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_tariff"))
    builder.adjust(2)
    
    await message.answer(
        f"📋 <b>Подтверждение тарифа</b>\n\n"
        f"Название: {data['name']}\n"
        f"Тип: {type_text}\n"
        f"Цена: {data['price'] // 100} ₽ / {data['period_days']} дней\n"
        f"Напоминание за: {data['reminder_days']} дней\n\n"
        f"📅 <b>Слоты:</b>\n{slots_text}",
        reply_markup=builder.as_markup()
    )
    await state.set_state(TariffStates.confirm)


@router.callback_query(F.data == "save_tariff", TariffStates.confirm)
async def save_tariff(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Save tariff to database."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    data = await state.get_data()
    editing = data.get("editing", False)
    tariff_id = data.get("tariff_id")
    
    if editing and tariff_id:
        # Update existing tariff
        result = await session.execute(
            select(Tariff).where(Tariff.id == tariff_id, Tariff.trainer_id == db_user.id)
        )
        tariff = result.scalar_one_or_none()
        
        if not tariff:
            await callback.answer("Тариф не найден", show_alert=True)
            return
        
        # Delete old slots
        for slot in (await session.execute(select(TariffSlot).where(TariffSlot.tariff_id == tariff_id))).scalars():
            await session.delete(slot)
        
        tariff.name = data["name"]
        tariff.type = data["type"]
        tariff.price = data["price"]
        tariff.period_days = data["period_days"]
        tariff.reminder_days_before = data["reminder_days"]
    else:
        # Create new tariff
        tariff = Tariff(
            trainer_id=db_user.id,
            name=data["name"],
            type=data["type"],
            price=data["price"],
            period_days=data["period_days"],
            reminder_days_before=data["reminder_days"]
        )
        session.add(tariff)
        await session.flush()  # Get ID
    
    # Create slots
    for slot_data in data["time_slots"]:
        slot = TariffSlot(
            tariff_id=tariff.id,
            weekday=slot_data["weekday"],
            start_time=slot_data["time"],
            duration_min=slot_data["duration"]
        )
        session.add(slot)
    
    await session.commit()
    await state.clear()
    
    await callback.message.edit_text(
        f"✅ Тариф <b>{'обновлен' if editing else 'создан'}</b> успешно!"
    )
    await callback.answer()


@router.callback_query(F.data == "cancel_tariff", TariffStates.confirm)
async def cancel_tariff(callback: CallbackQuery, state: FSMContext):
    """Cancel tariff creation/editing."""
    await state.clear()
    await callback.message.edit_text("❌ Создание тарифа отменено")
    await callback.answer()


@router.callback_query(F.data.startswith("toggle_tariff:"), TrainerFilter())
async def toggle_tariff(callback: CallbackQuery, session, db_user=None):
    """Toggle tariff active status."""
    tariff_id = int(callback.data.split(":")[1])
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    
    result = await session.execute(
        select(Tariff).where(Tariff.id == tariff_id, Tariff.trainer_id == db_user.id)
    )
    tariff = result.scalar_one_or_none()
    
    if not tariff:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    
    tariff.is_active = not tariff.is_active
    await session.commit()
    
    status = "включен" if tariff.is_active else "отключен"
    await callback.answer(f"Тариф {status}")
    
    # Refresh detail view (state=None: do not touch FSM here)
    await tariff_detail(callback, None, session, db_user)


@router.callback_query(F.data.startswith("delete_tariff:"), TrainerFilter())
async def delete_tariff(callback: CallbackQuery, session, db_user=None):
    """Delete tariff."""
    tariff_id = int(callback.data.split(":")[1])
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    
    result = await session.execute(
        select(Tariff).where(Tariff.id == tariff_id, Tariff.trainer_id == db_user.id)
    )
    tariff = result.scalar_one_or_none()
    
    if not tariff:
        await callback.answer("Тариф не найден", show_alert=True)
        return
    
    # Check if tariff has enrollments
    from db_models.models import Enrollment
    enrollments = await session.execute(
        select(Enrollment).where(Enrollment.tariff_id == tariff_id, Enrollment.is_active == True)
    )
    if enrollments.scalar_one_or_none():
        await callback.answer("❌ Нельзя удалить тариф с активными учениками", show_alert=True)
        return
    
    await session.delete(tariff)
    await session.commit()
    
    await callback.message.edit_text("✅ Тариф удален")
    await callback.answer()


@router.callback_query(F.data == "back_to_tariffs", TrainerFilter())
async def back_to_tariffs(callback: CallbackQuery, state: FSMContext, session):
    """Return to tariff list."""
    await state.clear()
    await show_tariffs(callback.message, session)
    await callback.answer()


def weekday_name(weekday: int) -> str:
    """Get weekday name in Russian."""
    names = {
        1: "Пн", 2: "Вт", 3: "Ср", 4: "Чт",
        5: "Пт", 6: "Сб", 7: "Вс"
    }
    return names.get(weekday, str(weekday))


def get_student_type_keyboard():
    """Get student type keyboard."""
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👶 Детский", callback_data="student_type:child"))
    builder.add(InlineKeyboardButton(text="👨‍🦳 Взрослый", callback_data="student_type:adult"))
    builder.adjust(1)
    return builder.as_markup()