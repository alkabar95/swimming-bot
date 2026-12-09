"""Start command and registration handlers."""
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from handlers.states import RegistrationStates
from handlers.keyboards import get_main_menu_keyboard, get_role_keyboard, get_student_type_keyboard, get_weekdays_keyboard
from handlers.filters import IsTrainerExistsFilter
from db_models.database import get_session
from db_models.models import User, UserRole, UserStatus, StudentType
from config.settings import settings


router = Router(name="start_registration")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, session):
    """Handle /start command."""
    # Check if user exists
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    user = result.scalar_one_or_none()
    
    if user:
        if user.status == UserStatus.PENDING:
            await message.answer(
                "⏳ Ваша заявка на рассмотрении у тренера. Пожалуйста, подождите подтверждения."
            )
            return
        elif user.status == UserStatus.REJECTED:
            await message.answer(
                "❌ Ваша заявка была отклонена. Обратитесь к тренеру для уточнения деталей."
            )
            return
        elif user.status == UserStatus.BLOCKED:
            await message.answer(
                "🚫 Ваш доступ заблокирован. Обратитесь к тренеру."
            )
            return
        
        # Active user - show main menu
        await show_main_menu(message, user)
        return
    
    # New user - check if trainer exists
    trainer_exists = await check_trainer_exists(session)
    
    if not trainer_exists:
        # First user can become trainer
        await message.answer(
            "👋 Добро пожаловать! Вы первый пользователь системы.\n\n"
            "Вы можете стать <b>тренером</b> (главным администратором) или выбрать другую роль.",
            reply_markup=get_role_keyboard()
        )
    else:
        # Trainer exists, user can be student or assistant
        await message.answer(
            "👋 Добро пожаловать в бота для учета тренировок по плаванию!\n\n"
            "Выберите вашу роль:",
            reply_markup=get_role_keyboard()
        )


async def check_trainer_exists(session) -> bool:
    """Check if trainer already exists."""
    result = await session.execute(
        select(User).where(
            User.role == UserRole.TRAINER,
            User.status == UserStatus.ACTIVE
        )
    )
    return result.scalar_one_or_none() is not None


async def show_main_menu(message: Message, user: User):
    """Show main menu based on user role."""
    role_text = {
        UserRole.TRAINER: "Тренер",
        UserRole.ASSISTANT: "Помощник",
        UserRole.STUDENT: "Ученик"
    }
    
    await message.answer(
        f"👋 С возвращением, {user.first_name}!\n"
        f"Ваша роль: <b>{role_text.get(user.role, user.role.value)}</b>",
        reply_markup=get_main_menu_keyboard(user.role.value)
    )


@router.callback_query(F.data.startswith("role:"))
async def process_role_choice(callback: CallbackQuery, state: FSMContext, session):
    """Process role selection."""
    role = callback.data.split(":")[1]
    
    # Check if trainer exists and user tries to become trainer
    trainer_exists = await check_trainer_exists(session)
    
    if role == "trainer":
        if trainer_exists:
            await callback.answer("❌ Тренер уже зарегистрирован в системе", show_alert=True)
            return
        
        # Create trainer
        user = User(
            telegram_id=callback.from_user.id,
            username=callback.from_user.username,
            first_name=callback.from_user.first_name,
            last_name=callback.from_user.last_name,
            role=UserRole.TRAINER,
            status=UserStatus.ACTIVE,
            confirmed_at=func.now()
        )
        session.add(user)
        await session.commit()
        
        await callback.message.edit_text(
            "✅ Вы успешно зарегистрированы как <b>Тренер</b>!\n\n"
            "Теперь вы можете создавать тарифы, расписание и управлять учениками."
        )
        await show_main_menu(callback.message, user)
        return
    
    # Student or Assistant - start registration flow
    await state.update_data(chosen_role=role)
    
    if role == "student":
        await callback.message.edit_text(
            "📝 Регистрация ученика\n\n"
            "Шаг 1 из 5: Введите <b>имя и фамилию</b> ученика:"
        )
        await state.set_state(RegistrationStates.student_name)
    else:  # assistant
        await callback.message.edit_text(
            "📝 Регистрация помощника\n\n"
            "Шаг 1 из 3: Введите <b>ваше имя и фамилию</b>:"
        )
        await state.set_state(RegistrationStates.assistant_name)
    
    await callback.answer()


@router.message(RegistrationStates.student_name)
async def process_student_name(message: Message, state: FSMContext):
    """Process student name."""
    await state.update_data(student_name=message.text.strip())
    
    await message.answer(
        "Шаг 2 из 5: Введите <b>телефон</b> ученика (или нажмите кнопку ниже):",
        reply_markup=get_phone_keyboard()
    )
    await state.set_state(RegistrationStates.student_phone)


@router.message(RegistrationStates.student_phone)
async def process_student_phone(message: Message, state: FSMContext):
    """Process student phone."""
    phone = message.contact.phone_number if message.contact else message.text.strip()
    await state.update_data(student_phone=phone)
    
    await message.answer(
        "Шаг 3 из 5: Введите <b>дату рождения</b> ученика в формате <b>ДД.ММ.ГГГГ</b>:"
    )
    await state.set_state(RegistrationStates.student_birth_date)


@router.message(RegistrationStates.student_birth_date)
async def process_student_birth_date(message: Message, state: FSMContext, session):
    """Process student birth date."""
    from datetime import datetime
    
    try:
        birth_date = datetime.strptime(message.text.strip(), "%d.%m.%Y").date()
    except ValueError:
        await message.answer("❌ Неверный формат даты. Используйте ДД.ММ.ГГГГ (например: 15.05.2010)")
        return
    
    await state.update_data(student_birth_date=birth_date)
    
    await message.answer(
        "Шаг 4 из 5: Выберите <b>тип ученика</b>:",
        reply_markup=get_student_type_keyboard()
    )
    await state.set_state(RegistrationStates.student_type)


@router.callback_query(F.data.startswith("student_type:"), RegistrationStates.student_type)
async def process_student_type(callback: CallbackQuery, state: FSMContext, session):
    """Process student type selection."""
    student_type = callback.data.split(":")[1]
    await state.update_data(student_type=StudentType(student_type))
    
    # Get available trainers
    result = await session.execute(
        select(User).where(
            User.role == UserRole.TRAINER,
            User.status == UserStatus.ACTIVE
        )
    )
    trainers = result.scalars().all()
    
    if len(trainers) == 1:
        # Auto-select if only one trainer
        await state.update_data(trainer_id=trainers[0].id)
        await finish_student_registration(callback.message, state, session, callback.from_user)
    else:
        # Show trainer selection
        from handlers.keyboards import get_student_list_keyboard
        trainer_list = [
            {"id": t.id, "first_name": t.first_name, "last_name": t.last_name or ""}
            for t in trainers
        ]
        await callback.message.edit_text(
            "Шаг 5 из 5: Выберите <b>тренера</b>:",
            reply_markup=get_student_list_keyboard(trainer_list, "select_trainer")
        )
        await state.set_state(RegistrationStates.student_trainer)
    
    await callback.answer()


@router.callback_query(F.data.startswith("select_trainer:"), RegistrationStates.student_trainer)
async def process_trainer_selection(callback: CallbackQuery, state: FSMContext, session):
    """Process trainer selection."""
    trainer_id = int(callback.data.split(":")[1])
    await state.update_data(trainer_id=trainer_id)
    await finish_student_registration(callback.message, state, session, callback.from_user)
    await callback.answer()


async def finish_student_registration(message: Message, state: FSMContext, session, from_user):
    """Finish student registration.

    ``from_user`` is the acting Telegram user. It MUST be passed explicitly:
    when this is called from a callback, ``message`` is ``callback.message``
    whose ``from_user`` is the BOT, not the registrant — writing that into
    telegram_id silently corrupts the account (the user can never be found
    again on /start).
    """
    data = await state.get_data()

    # Get trainer for notification
    result = await session.execute(
        select(User).where(User.id == data["trainer_id"])
    )
    trainer = result.scalar_one_or_none()
    if trainer is None:
        await message.answer("Тренер не найден. Попробуйте снова.")
        return
    
    student = User(
        telegram_id=from_user.id,
        username=from_user.username,
        first_name=data["student_name"].split()[0] if data["student_name"] else "Unknown",
        last_name=" ".join(data["student_name"].split()[1:]) if len(data["student_name"].split()) > 1 else "",
        phone=data["student_phone"],
        role=UserRole.STUDENT,
        status=UserStatus.PENDING,
        assigned_trainer_id=data["trainer_id"],
        student_type=data["student_type"],
        birth_date=data["student_birth_date"]
    )
    session.add(student)
    await session.commit()
    
    await state.clear()
    
    await message.answer(
        "✅ <b>Заявка отправлена тренеру!</b>\n\n"
        f"Тренер: {trainer.first_name} {trainer.last_name or ''}\n"
        "Ожидайте подтверждения. После подтверждения вы получите уведомление."
    )
    
    # Notify trainer (will be implemented with notifications)


@router.message(RegistrationStates.assistant_name)
async def process_assistant_name(message: Message, state: FSMContext):
    """Process assistant name."""
    await state.update_data(assistant_name=message.text.strip())
    
    await message.answer(
        "Шаг 2 из 3: Введите <b>ваш телефон</b> (или нажмите кнопку ниже):",
        reply_markup=get_phone_keyboard()
    )
    await state.set_state(RegistrationStates.assistant_phone)


@router.message(RegistrationStates.assistant_phone)
async def process_assistant_phone(message: Message, state: FSMContext):
    """Process assistant phone."""
    phone = message.contact.phone_number if message.contact else message.text.strip()
    await state.update_data(assistant_phone=phone)
    
    # Get trainers
    async for session in get_session():
        result = await session.execute(
            select(User).where(
                User.role == UserRole.TRAINER,
                User.status == UserStatus.ACTIVE
            )
        )
        trainers = result.scalars().all()
        
        if len(trainers) == 1:
            await state.update_data(trainer_id=trainers[0].id)
            await finish_assistant_registration(message, state, session, message.from_user)
        else:
            from handlers.keyboards import get_student_list_keyboard
            trainer_list = [
                {"id": t.id, "first_name": t.first_name, "last_name": t.last_name or ""}
                for t in trainers
            ]
            await message.answer(
                "Шаг 3 из 3: Выберите <b>тренера</b>:",
                reply_markup=get_student_list_keyboard(trainer_list, "select_trainer")
            )
            await state.set_state(RegistrationStates.assistant_trainer)


@router.callback_query(F.data.startswith("select_trainer:"), RegistrationStates.assistant_trainer)
async def process_assistant_trainer_selection(callback: CallbackQuery, state: FSMContext, session):
    """Process assistant trainer selection."""
    trainer_id = int(callback.data.split(":")[1])
    await state.update_data(trainer_id=trainer_id)
    await finish_assistant_registration(callback.message, state, session, callback.from_user)
    await callback.answer()


async def finish_assistant_registration(message: Message, state: FSMContext, session, from_user):
    """Finish assistant registration.

    ``from_user`` is the acting Telegram user, passed explicitly. When called
    from a callback, ``message`` is ``callback.message`` whose ``from_user`` is
    the BOT; and even from the text path ``message.edit_text`` would fail
    because a user's own message can't be edited by the bot. Both are why we
    take ``from_user`` and use ``answer`` below.
    """
    data = await state.get_data()

    result = await session.execute(
        select(User).where(User.id == data["trainer_id"])
    )
    trainer = result.scalar_one_or_none()
    if trainer is None:
        await message.answer("Тренер не найден. Попробуйте снова.")
        return
    
    assistant = User(
        telegram_id=from_user.id,
        username=from_user.username,
        first_name=data["assistant_name"].split()[0] if data["assistant_name"] else "Unknown",
        last_name=" ".join(data["assistant_name"].split()[1:]) if len(data["assistant_name"].split()) > 1 else "",
        phone=data["assistant_phone"],
        role=UserRole.ASSISTANT,
        status=UserStatus.PENDING,
        assigned_trainer_id=data["trainer_id"]
    )
    session.add(assistant)
    await session.commit()
    
    await state.clear()
    
    await message.answer(
        "✅ <b>Заявка на роль помощника отправлена тренеру!</b>\n\n"
        f"Тренер: {trainer.first_name} {trainer.last_name or ''}\n"
        "Ожидайте подтверждения."
    )


def get_phone_keyboard():
    """Get keyboard with phone request button."""
    from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
    from aiogram.utils.keyboard import ReplyKeyboardBuilder
    
    builder = ReplyKeyboardBuilder()
    builder.add(KeyboardButton(text="📱 Отправить мой номер", request_contact=True))
    builder.add(KeyboardButton(text="❌ Отмена"))
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)


@router.message(Command("help"))
async def cmd_help(message: Message, session):
    """Handle /help command."""
    result = await session.execute(
        select(User).where(User.telegram_id == message.from_user.id)
    )
    user = result.scalar_one_or_none()
    
    if not user or user.status != UserStatus.ACTIVE:
        await message.answer(
            "Сначала зарегистрируйтесь командой /start"
        )
        return
    
    help_texts = {
        UserRole.TRAINER: (
            "🤖 <b>Справка для тренера</b>\n\n"
            "📊 <b>Dashboard</b> — общая статистика\n"
            "📅 <b>Расписание</b> — просмотр и управление занятиями\n"
            "✅ <b>Посещаемость</b> — отметка пришедших/не пришедших\n"
            "💰 <b>Финансы</b> — должники, оплаты, статус учеников\n"
            "⚙️ <b>Тарифы</b> — создание и редактирование тарифов\n"
            "📈 <b>Отчёты</b> — недельные и месячные сводки\n"
            "👥 <b>Пользователи</b> — подтверждение заявок, управление ролями\n"
            "🔔 <b>Уведомления</b> — настройка напоминаний\n\n"
            "/cancel — прервать текущее действие"
        ),
        UserRole.ASSISTANT: (
            "🤖 <b>Справка для помощника</b>\n\n"
            "📊 <b>Dashboard</b> — статистика по вашим группам\n"
            "📅 <b>Расписание</b> — просмотр занятий\n"
            "✅ <b>Посещаемость</b> — отметка посещаемости\n"
            "💰 <b>Финансы</b> — просмотр должников, отметка оплат\n"
            "📈 <b>Отчёты</b> — недельные и месячные сводки\n\n"
            "/cancel — прервать текущее действие"
        ),
        UserRole.STUDENT: (
            "🤖 <b>Справка для ученика</b>\n\n"
            "📅 <b>Моё расписание</b> — ближайшие занятия\n"
            "💰 <b>Мой статус оплаты</b> — до какой даты оплачено\n"
            "📜 <b>История посещений</b> — последние 20 занятий\n"
            "📈 <b>Мой отчёт</b> — ваша посещаемость за период\n\n"
            "/cancel — прервать текущее действие"
        )
    }
    
    await message.answer(help_texts.get(user.role, "Справка недоступна"))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    """Handle /cancel command."""
    await state.clear()
    await message.answer("❌ Действие отменено. Вернулись в главное меню.")