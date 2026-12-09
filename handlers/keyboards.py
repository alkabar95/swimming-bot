"""Common keyboards and inline buttons."""
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from aiogram.enums import ParseMode


def get_main_menu_keyboard(user_role: str) -> ReplyKeyboardMarkup:
    """Get main menu keyboard based on user role."""
    builder = ReplyKeyboardBuilder()
    
    if user_role == "trainer":
        builder.add(KeyboardButton(text="📊 Dashboard"))
        builder.add(KeyboardButton(text="📅 Расписание"))
        builder.add(KeyboardButton(text="✅ Посещаемость"))
        builder.add(KeyboardButton(text="💰 Финансы"))
        builder.add(KeyboardButton(text="⚙️ Тарифы"))
        builder.add(KeyboardButton(text="📈 Отчёты"))
        builder.add(KeyboardButton(text="👥 Пользователи"))
        builder.add(KeyboardButton(text="🔔 Уведомления"))
    elif user_role == "assistant":
        builder.add(KeyboardButton(text="📊 Dashboard"))
        builder.add(KeyboardButton(text="📅 Расписание"))
        builder.add(KeyboardButton(text="✅ Посещаемость"))
        builder.add(KeyboardButton(text="💰 Финансы"))
        builder.add(KeyboardButton(text="📈 Отчёты"))
    else:  # student
        builder.add(KeyboardButton(text="📅 Моё расписание"))
        builder.add(KeyboardButton(text="💰 Мой статус оплаты"))
        builder.add(KeyboardButton(text="📜 История посещений"))
        builder.add(KeyboardButton(text="📈 Мой отчёт"))
    
    builder.add(KeyboardButton(text="❓ Помощь"))
    builder.adjust(2, 1)  # Layout: 2 buttons in first row, 1 in second
    return builder.as_markup(resize_keyboard=True)


def get_role_keyboard() -> InlineKeyboardMarkup:
    """Get keyboard for choosing user role."""
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👨‍🏫 Я тренер", callback_data="role:trainer"))
    builder.add(InlineKeyboardButton(text="👥 Я ученик", callback_data="role:student"))
    builder.add(InlineKeyboardButton(text="👤 Я помощник", callback_data="role:assistant"))
    builder.adjust(1)
    return builder.as_markup()


def get_student_type_keyboard() -> InlineKeyboardMarkup:
    """Get keyboard for choosing student type."""
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👶 Детский", callback_data="student_type:child"))
    builder.add(InlineKeyboardButton(text="👨‍🦳 Взрослый", callback_data="student_type:adult"))
    builder.adjust(1)
    return builder.as_markup()


def get_weekdays_keyboard(selected_weekdays: list = None) -> InlineKeyboardMarkup:
    """Get keyboard for selecting weekdays."""
    builder = InlineKeyboardBuilder()
    weekdays_data = [
        ("Пн", 1), ("Вт", 2), ("Ср", 3), ("Чт", 4), 
        ("Пт", 5), ("Сб", 6), ("Вс", 7)
    ]
    
    for day, num in weekdays_data:
        status = "✅" if selected_weekdays and num in selected_weekdays else "⬜"
        builder.add(InlineKeyboardButton(
            text=f"{status} {day}", 
            callback_data=f"weekday:{num}"
        ))
    
    builder.add(InlineKeyboardButton(text="👉 Готово", callback_data="weekdays_done"))
    builder.adjust(4)
    return builder.as_markup()


def get_attendance_keyboard(lesson_id: int, attendance_data: list) -> InlineKeyboardMarkup:
    """Get attendance marking keyboard for a lesson.

    Each button cycles the student's status. Changes persist immediately on
    tap (callback ``att:<lesson_id>:<student_id>:<new_status>``), so there is
    no fragile "pending changes in FSM" state to lose.
    """
    builder = InlineKeyboardBuilder()
    
    for student_data in attendance_data:
        student_id = student_data["id"]
        student_name = student_data["name"]
        current_status = student_data["status"]
        
        if current_status == "present":
            # present -> absent
            text = f"✅ {student_name}"
            new_status = "absent"
        elif current_status == "absent":
            # absent -> not_marked (clear)
            text = f"❌ {student_name}"
            new_status = "not_marked"
        else:
            # not_marked -> present
            text = f"⬜ {student_name}"
            new_status = "present"
        
        builder.add(InlineKeyboardButton(
            text=text,
            callback_data=f"att:{lesson_id}:{student_id}:{new_status}"
        ))
    
    builder.add(InlineKeyboardButton(text="✅ Отметить всех пришедшими", callback_data=f"att_all:{lesson_id}:present"))
    builder.add(InlineKeyboardButton(text="💾 Готово", callback_data=f"att_done:{lesson_id}"))
    builder.adjust(1)
    return builder.as_markup()


def get_student_list_keyboard(students: list, callback_prefix: str) -> InlineKeyboardMarkup:
    """Get keyboard with list of students."""
    builder = InlineKeyboardBuilder()
    
    for student in students:
        name = f"{student['first_name']} {student['last_name'] or ''}"
        builder.add(InlineKeyboardButton(
            text=name, 
            callback_data=f"{callback_prefix}:{student['id']}"
        ))
    
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back"))
    builder.adjust(1)
    return builder.as_markup()


def get_tariff_keyboard(tariffs: list) -> InlineKeyboardMarkup:
    """Get keyboard with list of tariffs."""
    builder = InlineKeyboardBuilder()
    
    for tariff in tariffs:
        type_text = "👶" if tariff["type"] == "child" else "👨‍🦳"
        text = f"{type_text} {tariff['name']} - {tariff['price'] // 100} ₽/{tariff['period_days']}д"
        builder.add(InlineKeyboardButton(
            text=text,
            callback_data=f"tariff:{tariff['id']}"
        ))
    
    builder.add(InlineKeyboardButton(text="➕ Создать тариф", callback_data="create_tariff"))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="back"))
    builder.adjust(1)
    return builder.as_markup()