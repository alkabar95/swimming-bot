"""User management handlers.

Lets a trainer (and the trainer's assistants) manage subordinate accounts:
add, edit, delete, approve/reject pending requests, block/unblock.

Permission model
----------------
* ``trainer_scope_id`` is the id of the trainer whose roster we operate on:
  the trainer themselves, or the assistant's ``assigned_trainer_id``.
* Students are manageable by the trainer AND their assistants.
* Assistants are manageable by the trainer ONLY.
* Trainers are never manageable through this module.

All FKs that point at ``users.id`` use the internal ``db_user.id`` provided
by ``DatabaseMiddleware`` — never the raw Telegram id.
"""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from datetime import datetime

from handlers.states import UserManagementStates
from handlers.keyboards import get_main_menu_keyboard
from handlers.filters import AssistantFilter, TrainerFilter
from db_models.models import (
    User, UserRole, UserStatus, StudentType,
    Tariff, Enrollment, Attendance,
)
from datetime import date
from datetime import datetime as AppDatetime  # datetime.strptime for edit validation


router = Router(name="users")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def trainer_scope_id(db_user: User) -> int:
    """Return the trainer id whose roster the acting user operates on."""
    if db_user.role == UserRole.TRAINER:
        return db_user.id
    return db_user.assigned_trainer_id


def can_manage(db_user: User, target: User) -> bool:
    """Whether ``db_user`` may manage ``target``."""
    if target is None:
        return False
    scope = trainer_scope_id(db_user)
    if target.role == UserRole.STUDENT:
        return target.assigned_trainer_id == scope
    if target.role == UserRole.ASSISTANT:
        # Only the trainer manages assistants.
        return db_user.role == UserRole.TRAINER and target.assigned_trainer_id == scope
    return False


def _status_badge(status: UserStatus) -> str:
    return {
        UserStatus.ACTIVE: "🟢 активен",
        UserStatus.PENDING: "🟡 ожидает подтверждения",
        UserStatus.REJECTED: "🔴 отклонён",
        UserStatus.BLOCKED: "⛔ заблокирован",
    }.get(status, str(status))


def _full_name(u: User) -> str:
    return f"{u.first_name} {u.last_name or ''}".strip()


async def _notify(bot, telegram_id, text: str):
    """Best-effort DM to a user; silently ignore delivery failures."""
    if not telegram_id:
        return
    try:
        await bot.send_message(telegram_id, text)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Entry + top menu
# --------------------------------------------------------------------------- #

@router.message(F.text == "👥 Пользователи", AssistantFilter())
async def users_menu(message: Message, session, db_user=None):
    if db_user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    await message.answer(
        "👥 <b>Управление пользователями</b>\n\nВыберите раздел:",
        reply_markup=_menu_kb(db_user),
    )


def _menu_kb(db_user: User):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📋 Заявки", callback_data="users:pending"))
    builder.add(InlineKeyboardButton(text="👥 Ученики", callback_data="users:students"))
    if db_user.role == UserRole.TRAINER:
        builder.add(InlineKeyboardButton(text="👤 Помощники", callback_data="users:assistants"))
    builder.add(InlineKeyboardButton(text="➕ Добавить ученика", callback_data="users:add"))
    builder.adjust(2)
    return builder.as_markup()


@router.callback_query(F.data == "users:menu", AssistantFilter())
async def users_menu_cb(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    await callback.message.edit_text(
        "👥 <b>Управление пользователями</b>\n\nВыберите раздел:",
        reply_markup=_menu_kb(db_user),
    )
    await callback.answer()


# --------------------------------------------------------------------------- #
# Lists: pending / students / assistants
# --------------------------------------------------------------------------- #

async def _list_users(session, scope_id: int, role: UserRole, statuses):
    result = await session.execute(
        select(User)
        .where(
            User.assigned_trainer_id == scope_id,
            User.role == role,
            User.status.in_(statuses),
        )
        .order_by(User.status, User.first_name)
    )
    return result.scalars().all()


def _user_list_kb(users, back_cb="users:menu"):
    builder = InlineKeyboardBuilder()
    for u in users:
        role_icon = "👤" if u.role == UserRole.ASSISTANT else (
            "👶" if u.student_type == StudentType.CHILD else "🧑"
        )
        mark = {
            UserStatus.PENDING: "🟡",
            UserStatus.ACTIVE: "🟢",
            UserStatus.BLOCKED: "⛔",
            UserStatus.REJECTED: "🔴",
        }.get(u.status, "")
        builder.add(InlineKeyboardButton(
            text=f"{mark}{role_icon} {_full_name(u)}",
            callback_data=f"uview:{u.id}",
        ))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=back_cb))
    builder.adjust(1)
    return builder.as_markup()


@router.callback_query(F.data == "users:pending", AssistantFilter())
async def list_pending(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    scope = trainer_scope_id(db_user)
    roles = [UserRole.STUDENT]
    if db_user.role == UserRole.TRAINER:
        roles.append(UserRole.ASSISTANT)
    result = await session.execute(
        select(User)
        .where(
            User.assigned_trainer_id == scope,
            User.role.in_(roles),
            User.status == UserStatus.PENDING,
        )
        .order_by(User.role, User.first_name)
    )
    users = result.scalars().all()
    if not users:
        await callback.message.edit_text(
            "📋 <b>Заявки</b>\n\nНовых заявок нет.",
            reply_markup=_user_list_kb([]),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        f"📋 <b>Заявки на подтверждение ({len(users)})</b>\n\nВыберите заявку:",
        reply_markup=_user_list_kb(users),
    )
    await callback.answer()


@router.callback_query(F.data == "users:students", AssistantFilter())
async def list_students(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    scope = trainer_scope_id(db_user)
    users = await _list_users(
        session, scope, UserRole.STUDENT,
        [UserStatus.ACTIVE, UserStatus.BLOCKED, UserStatus.PENDING],
    )
    if not users:
        await callback.message.edit_text(
            "👥 <b>Ученики</b>\n\nСписок пуст.",
            reply_markup=_user_list_kb([]),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        f"👥 <b>Ученики ({len(users)})</b>\n\nВыберите ученика:",
        reply_markup=_user_list_kb(users),
    )
    await callback.answer()


@router.callback_query(F.data == "users:assistants", TrainerFilter())
async def list_assistants(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    users = await _list_users(
        session, db_user.id, UserRole.ASSISTANT,
        [UserStatus.ACTIVE, UserStatus.BLOCKED, UserStatus.PENDING],
    )
    if not users:
        await callback.message.edit_text(
            "👤 <b>Помощники</b>\n\nСписок пуст.",
            reply_markup=_user_list_kb([]),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        f"👤 <b>Помощники ({len(users)})</b>\n\nВыберите помощника:",
        reply_markup=_user_list_kb(users),
    )
    await callback.answer()


# --------------------------------------------------------------------------- #
# User card
# --------------------------------------------------------------------------- #

async def _get_target(session, user_id: int):
    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def _show_user_card(message, session, target: User, db_user: User):
    role_text = {
        UserRole.STUDENT: "Ученик",
        UserRole.ASSISTANT: "Помощник",
        UserRole.TRAINER: "Тренер",
    }.get(target.role, str(target.role))

    lines = [
        f"👤 <b>{_full_name(target)}</b>",
        f"Роль: {role_text}",
        f"Статус: {_status_badge(target.status)}",
    ]
    if target.role == UserRole.STUDENT and target.student_type:
        lines.append("Тип: " + ("👶 детский" if target.student_type == StudentType.CHILD else "🧑 взрослый"))
    if target.birth_date:
        lines.append(f"🎂 Дата рождения: {target.birth_date.strftime('%d.%m.%Y')}")
    if target.phone:
        lines.append(f"📞 Телефон: {target.phone}")
    if target.username:
        lines.append(f"Telegram: @{target.username}")
    if target.telegram_id is None:
        lines.append("<i>Аккаунт добавлен вручную (ещё не привязан к Telegram)</i>")

    # Payment info: a student may be on several tariffs — list each one's
    # paid_until. scalar_one_or_none would crash on multiple active rows.
    if target.role == UserRole.STUDENT and target.status == UserStatus.ACTIVE:
        active_enrs = (await session.execute(
            select(Enrollment).where(
                Enrollment.student_id == target.id,
                Enrollment.is_active == True,
            ).options(selectinload(Enrollment.tariff))
        )).scalars().all()
        for enr in active_enrs:
            tname = enr.tariff.name if enr.tariff else f"тариф #{enr.tariff_id}"
            if enr.paid_until:
                lines.append(f"💳 {tname}: оплачено до {enr.paid_until.strftime('%d.%m.%Y')}")
            else:
                lines.append(f"💳 {tname}: оплата <b>не отмечена</b>")

    builder = InlineKeyboardBuilder()
    if target.status == UserStatus.PENDING:
        builder.add(InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"uapprove:{target.id}"))
        builder.add(InlineKeyboardButton(text="🔴 Отклонить", callback_data=f"ureject:{target.id}"))
    if target.status == UserStatus.ACTIVE:
        builder.add(InlineKeyboardButton(text="⛔ Заблокировать", callback_data=f"ublock:{target.id}"))
    if target.status in (UserStatus.BLOCKED, UserStatus.REJECTED):
        builder.add(InlineKeyboardButton(text="♻️ Разблокировать", callback_data=f"uunblock:{target.id}"))
    builder.add(InlineKeyboardButton(text="✏️ Изменить данные", callback_data=f"uedit:{target.id}"))
    if target.role == UserRole.STUDENT and target.status == UserStatus.ACTIVE:
        builder.add(InlineKeyboardButton(text="📘 Записать на тариф", callback_data=f"uenroll:{target.id}"))
    builder.add(InlineKeyboardButton(text="🗑 Удалить", callback_data=f"udel:{target.id}"))

    back = "users:assistants" if target.role == UserRole.ASSISTANT else "users:students"
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=back))
    builder.adjust(2)

    await message.edit_text("\n".join(lines), reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("uview:"), AssistantFilter())
async def view_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа к этому пользователю", show_alert=True)
        return
    await _show_user_card(callback.message, session, target, db_user)
    await callback.answer()


# --------------------------------------------------------------------------- #
# Status actions: approve / reject / block / unblock
# --------------------------------------------------------------------------- #

@router.callback_query(F.data.startswith("uapprove:"), AssistantFilter())
async def approve_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    target.status = UserStatus.ACTIVE
    target.confirmed_at = datetime.now()
    await session.commit()
    await _notify(
        callback.bot, target.telegram_id,
        "✅ Ваша заявка подтверждена! Отправьте /start, чтобы открыть меню.",
    )
    await callback.answer("Подтверждено")
    await _show_user_card(callback.message, session, target, db_user)


@router.callback_query(F.data.startswith("ureject:"), AssistantFilter())
async def reject_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    target.status = UserStatus.REJECTED
    await session.commit()
    await _notify(callback.bot, target.telegram_id, "❌ Ваша заявка отклонена тренером.")
    await callback.answer("Отклонено")
    await _show_user_card(callback.message, session, target, db_user)


@router.callback_query(F.data.startswith("ublock:"), AssistantFilter())
async def block_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    target.status = UserStatus.BLOCKED
    await session.commit()
    await _notify(callback.bot, target.telegram_id, "🚫 Ваш доступ заблокирован тренером.")
    await callback.answer("Заблокировано")
    await _show_user_card(callback.message, session, target, db_user)


@router.callback_query(F.data.startswith("uunblock:"), AssistantFilter())
async def unblock_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    target.status = UserStatus.ACTIVE
    target.confirmed_at = target.confirmed_at or datetime.now()
    await session.commit()
    await _notify(callback.bot, target.telegram_id, "♻️ Ваш доступ восстановлен. Отправьте /start.")
    await callback.answer("Разблокировано")
    await _show_user_card(callback.message, session, target, db_user)


# --------------------------------------------------------------------------- #
# Delete (with confirmation)
# --------------------------------------------------------------------------- #

@router.callback_query(F.data.startswith("udel:"), AssistantFilter())
async def delete_user_confirm(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"udelok:{target.id}"))
    builder.add(InlineKeyboardButton(text="👉 Отмена", callback_data=f"uview:{target.id}"))
    builder.adjust(1)
    await callback.message.edit_text(
        f"🗑 Удалить <b>{_full_name(target)}</b>?\n\n"
        "Будут удалены записи на тарифы и посещаемость этого пользователя. "
        "Платежи сохранятся в истории. Действие необратимо.",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("udelok:"), AssistantFilter())
async def delete_user(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    name = _full_name(target)
    # Clean up dependent rows that feed schedule/finance views.
    for att in (await session.execute(
        select(Attendance).where(Attendance.student_id == target.id)
    )).scalars().all():
        await session.delete(att)
    for enr in (await session.execute(
        select(Enrollment).where(Enrollment.student_id == target.id)
    )).scalars().all():
        await session.delete(enr)
    await session.delete(target)
    await session.commit()
    await callback.answer("Удалено")

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 К пользователям", callback_data="users:menu"))
    await callback.message.edit_text(
        f"🗑 Пользователь <b>{name}</b> удалён.",
        reply_markup=builder.as_markup(),
    )


# --------------------------------------------------------------------------- #
# Edit name
# --------------------------------------------------------------------------- #

@router.callback_query(F.data.startswith("uedit:"), AssistantFilter())
async def edit_user_menu(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Show the field picker for editing a managed user.

    The trainer can change not just the name but also phone, birth date and
    the payment date (active enrollment's paid_until).
    """
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.update_data(edit_user_id=target.id)

    # Count active enrollments: a student may legitimately be on several tariffs,
    # so never assume exactly one (scalar_one_or_none would crash).
    active_enrs = []
    if target.role == UserRole.STUDENT:
        active_enrs = (await session.execute(
            select(Enrollment).where(
                Enrollment.student_id == target.id,
                Enrollment.is_active == True,
            )
        )).scalars().all()

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👤 Имя и фамилия", callback_data=f"ueditf:name:{target.id}"))
    builder.add(InlineKeyboardButton(text="📞 Телефон", callback_data=f"ueditf:phone:{target.id}"))
    builder.add(InlineKeyboardButton(text="🎂 Дата рождения", callback_data=f"ueditf:birth:{target.id}"))
    if active_enrs:
        # Dispatcher picks the enrollment (direct if one, picker if several).
        builder.add(InlineKeyboardButton(text="💳 Дата оплаты", callback_data=f"uepaid:{target.id}"))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=f"uview:{target.id}"))
    builder.adjust(1)

    await callback.message.edit_text(
        f"✏️ <b>Редактирование: </b>{_full_name(target)}\n\n"
        "Выберите, что изменить:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ueditf:"), AssistantFilter())
async def edit_user_field(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Route to the input step for the chosen field."""
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    _, field, target_id_s = callback.data.split(":")
    target_id = int(target_id_s)
    target = await _get_target(session, target_id)
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.update_data(edit_user_id=target.id)

    prompts = {
        "name": (
            UserManagementStates.edit_name,
            f"✏️ Введите новое <b>имя и фамилию</b> для «{_full_name(target)}»:",
        ),
        "phone": (
            UserManagementStates.edit_phone,
            f"📞 Введите новый <b>телефон</b> для «{_full_name(target)}»\n(или «-», чтобы очистить):",
        ),
        "birth": (
            UserManagementStates.edit_birth,
            f"🎂 Введите новую <b>дату рождения</b> (ДД.ММ.ГГГГ)\nтекущая: "
            f"{target.birth_date.strftime('%d.%m.%Y') if target.birth_date else '—'}",
        ),
    }
    if field not in prompts:
        await callback.answer("Неизвестное поле", show_alert=True)
        return
    new_state, text = prompts[field]
    await state.set_state(new_state)
    await callback.message.edit_text(text)
    await callback.answer()


async def _edit_done(message, state, target, text, back_to_edit: bool = True):
    """Common footer after a successful field edit."""
    await state.clear()
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 К карточке", callback_data=f"uview:{target.id}"))
    builder.add(InlineKeyboardButton(text="✏️ Ещё изменить", callback_data=f"uedit:{target.id}"))
    builder.adjust(1)
    await message.answer(text, reply_markup=builder.as_markup())


@router.message(UserManagementStates.edit_name)
async def edit_user_name(message: Message, state: FSMContext, session, db_user=None):
    data = await state.get_data()
    user_id = data.get("edit_user_id")
    target = await _get_target(session, user_id) if user_id else None
    if not can_manage(db_user, target):
        await state.clear()
        await message.answer("Пользователь не найден или нет доступа.")
        return
    parts = message.text.strip().split()
    if not parts:
        await message.answer("Имя не может быть пустым. Введите имя и фамилию:")
        return
    target.first_name = parts[0]
    target.last_name = " ".join(parts[1:]) if len(parts) > 1 else ""
    await session.commit()
    await _edit_done(message, state, target, f"✅ Имя обновлено: <b>{_full_name(target)}</b>")


@router.message(UserManagementStates.edit_phone)
async def edit_user_phone(message: Message, state: FSMContext, session, db_user=None):
    data = await state.get_data()
    user_id = data.get("edit_user_id")
    target = await _get_target(session, user_id) if user_id else None
    if not can_manage(db_user, target):
        await state.clear()
        await message.answer("Пользователь не найден или нет доступа.")
        return
    value = message.text.strip()
    if not value:
        await message.answer("Введите телефон (или «-», чтобы очистить):")
        return
    if value == "-":
        target.phone = None
        await session.commit()
        await _edit_done(message, state, target, f"📞 Телефон для <b>{_full_name(target)}</b> очищен.")
    else:
        target.phone = value
        await session.commit()
        await _edit_done(message, state, target, f"📞 Телефон обновлён: <b>{value}</b>")


@router.message(UserManagementStates.edit_birth)
async def edit_user_birth(message: Message, state: FSMContext, session, db_user=None):
    data = await state.get_data()
    user_id = data.get("edit_user_id")
    target = await _get_target(session, user_id) if user_id else None
    if not can_manage(db_user, target):
        await state.clear()
        await message.answer("Пользователь не найден или нет доступа.")
        return
    value = message.text.strip()
    try:
        birth = AppDatetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        await message.answer("❌ Неверный формат. Введите дату как <b>ДД.ММ.ГГГГ</b> (например: 15.05.2010)")
        return
    target.birth_date = birth
    await session.commit()
    await _edit_done(message, state, target,
                     f"🎂 Дата рождения для <b>{_full_name(target)}</b> обновлена: {birth.strftime('%d.%m.%Y')}")


@router.callback_query(F.data.startswith("uepaid:"), AssistantFilter())
async def choose_paid_enrollment(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    """Pick which tariff's payment date to edit, then prompt.

    A student may be enrolled on several tariffs, so we never assume one. One
    active enrollment -> prompt directly; several -> show a per-tariff picker.
    """
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target):
        await callback.answer("Нет доступа", show_alert=True)
        return
    enrs = (await session.execute(
        select(Enrollment).where(
            Enrollment.student_id == target.id,
            Enrollment.is_active == True,
        ).options(selectinload(Enrollment.tariff))
    )).scalars().all()
    if not enrs:
        await callback.answer("Нет активной записи на тариф", show_alert=True)
        return
    if len(enrs) == 1:
        await _prompt_paid(callback.message, state, target, enrs[0])
        await callback.answer()
        return
    builder = InlineKeyboardBuilder()
    for e in enrs:
        tname = e.tariff.name if e.tariff else f"тариф #{e.tariff_id}"
        paid = e.paid_until.strftime('%d.%m.%Y') if e.paid_until else "не отмечена"
        builder.add(InlineKeyboardButton(text=f"{tname} ({paid})", callback_data=f"uepaidsel:{e.id}"))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=f"uedit:{target.id}"))
    builder.adjust(1)
    await callback.message.edit_text(
        f"💳 <b>{_full_name(target)}</b> записан на несколько тарифов.\n"
        "Выберите, по какому изменить дату оплаты:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("uepaidsel:"), AssistantFilter())
async def chosen_paid_enrollment(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    enr_id = int(callback.data.split(":")[1])
    enr = (await session.execute(
        select(Enrollment).where(Enrollment.id == enr_id)
        .options(selectinload(Enrollment.tariff), selectinload(Enrollment.student))
    )).scalar_one_or_none()
    if enr is None or not can_manage(db_user, enr.student):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await _prompt_paid(callback.message, state, enr.student, enr)
    await callback.answer()


async def _prompt_paid(message, state, target, enr):
    """Store the chosen enrollment and ask for the new payment date."""
    await state.update_data(edit_user_id=target.id, edit_enr_id=enr.id)
    await state.set_state(UserManagementStates.edit_paid_until)
    tname = enr.tariff.name if enr.tariff else "тариф"
    current = enr.paid_until.strftime('%d.%m.%Y') if enr.paid_until else "не отмечена"
    await message.edit_text(
        f"💳 Тариф «{tname}» — оплата сейчас: {current}\n\n"
        "Введите новую <b>дату оплаты</b> (ДД.ММ.ГГГГ) — оплачено ДО этой даты\n"
        "(или «-», чтобы снять отметку оплаты):"
    )


@router.message(UserManagementStates.edit_paid_until)
async def edit_user_paid_until(message: Message, state: FSMContext, session, db_user=None):
    """Edit paid_until of the specific enrollment chosen earlier (edit_enr_id)."""
    data = await state.get_data()
    user_id = data.get("edit_user_id")
    enr_id = data.get("edit_enr_id")
    target = await _get_target(session, user_id) if user_id else None
    if not can_manage(db_user, target):
        await state.clear()
        await message.answer("Пользователь не найден или нет доступа.")
        return
    enr = None
    if enr_id:
        enr = (await session.execute(
            select(Enrollment).where(
                Enrollment.id == enr_id,
                Enrollment.student_id == target.id,
            )
        )).scalar_one_or_none()
    if enr is None:
        await state.clear()
        await message.answer(
            f"❌ Запись на тариф не найдена. Откройте карточку «{_full_name(target)}» и выберите «💳 Дата оплаты» заново."
        )
        return

    value = message.text.strip()
    if value == "-":
        enr.paid_until = None
        await session.commit()
        await _edit_done(message, state, target,
                         f"💳 Отметка оплаты для <b>{_full_name(target)}</b> снята (появится в должниках).")
        return
    try:
        paid_until = AppDatetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        await message.answer("❌ Неверный формат. Введите дату как <b>ДД.ММ.ГГГГ</b> (например: 31.12.2026)")
        return
    enr.paid_until = paid_until
    await session.commit()
    await _edit_done(message, state, target,
                     f"💳 Оплачено до <b>{paid_until.strftime('%d.%m.%Y')}</b> для <b>{_full_name(target)}</b>.")


# --------------------------------------------------------------------------- #
# Add a student manually
# --------------------------------------------------------------------------- #

@router.callback_query(F.data == "users:add", AssistantFilter())
async def add_student_start(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    await state.set_state(UserManagementStates.add_name)
    await callback.message.edit_text(
        "➕ <b>Новый ученик</b>\n\nШаг 1 из 3: введите <b>имя и фамилию</b>:"
    )
    await callback.answer()


@router.message(UserManagementStates.add_name)
async def add_student_name(message: Message, state: FSMContext):
    parts = message.text.strip().split()
    if not parts:
        await message.answer("Имя не может быть пустым. Введите имя и фамилию:")
        return
    await state.update_data(
        new_first=parts[0],
        new_last=" ".join(parts[1:]) if len(parts) > 1 else "",
    )
    await state.set_state(UserManagementStates.add_phone)
    await message.answer("Шаг 2 из 3: введите <b>телефон</b> (или «-», чтобы пропустить):")


@router.message(UserManagementStates.add_phone)
async def add_student_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    await state.update_data(new_phone=None if phone == "-" else phone)
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👶 Детский", callback_data="addtype:child"))
    builder.add(InlineKeyboardButton(text="🧑 Взрослый", callback_data="addtype:adult"))
    builder.adjust(2)
    await state.set_state(UserManagementStates.add_type)
    await message.answer("Шаг 3 из 3: выберите <b>тип ученика</b>:", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("addtype:"), UserManagementStates.add_type, AssistantFilter())
async def add_student_finish(callback: CallbackQuery, state: FSMContext, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        await state.clear()
        return
    stype = StudentType(callback.data.split(":")[1])
    data = await state.get_data()
    scope = trainer_scope_id(db_user)

    student = User(
        telegram_id=None,
        username=None,
        first_name=data["new_first"],
        last_name=data.get("new_last", ""),
        phone=data.get("new_phone"),
        role=UserRole.STUDENT,
        status=UserStatus.ACTIVE,          # added by staff => pre-approved
        assigned_trainer_id=scope,
        student_type=stype,
        confirmed_at=datetime.now(),
    )
    session.add(student)
    await session.commit()
    await state.clear()

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 К карточке", callback_data=f"uview:{student.id}"))
    builder.add(InlineKeyboardButton(text="➕ Ещё ученик", callback_data="users:add"))
    builder.adjust(1)
    await callback.message.edit_text(
        f"✅ Ученик <b>{_full_name(student)}</b> добавлен.\n\n"
        "Запишите его на тариф в разделе «Финансы», чтобы начать учёт занятий и оплат.",
        reply_markup=builder.as_markup(),
    )
    await callback.answer("Добавлено")


# --------------------------------------------------------------------------- #
# Enroll a student onto a tariff (creates Enrollment + generates lessons)
# --------------------------------------------------------------------------- #

@router.callback_query(F.data.startswith("uenroll:"), AssistantFilter())
async def enroll_pick_tariff(callback: CallbackQuery, session, db_user=None):
    target = await _get_target(session, int(callback.data.split(":")[1]))
    if not can_manage(db_user, target) or target.role != UserRole.STUDENT:
        await callback.answer("Нет доступа", show_alert=True)
        return
    scope = trainer_scope_id(db_user)
    result = await session.execute(
        select(Tariff).where(
            Tariff.trainer_id == scope,
            Tariff.is_active == True,
        ).order_by(Tariff.name)
    )
    tariffs = result.scalars().all()
    if not tariffs:
        builder = InlineKeyboardBuilder()
        builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=f"uview:{target.id}"))
        await callback.message.edit_text(
            "❌ Нет активных тарифов. Сначала создайте тариф в разделе «⚙️ Тарифы».",
            reply_markup=builder.as_markup(),
        )
        await callback.answer()
        return

    # Which tariffs the student is already enrolled on (active).
    result = await session.execute(
        select(Enrollment.tariff_id).where(
            Enrollment.student_id == target.id,
            Enrollment.is_active == True,
        )
    )
    already = set(result.scalars().all())

    builder = InlineKeyboardBuilder()
    for t in tariffs:
        if t.id in already:
            continue
        icon = "👶" if t.type == StudentType.CHILD else "🧑"
        builder.add(InlineKeyboardButton(
            text=f"{icon} {t.name} ({t.price // 100} ₽)",
            callback_data=f"uenrollok:{target.id}:{t.id}",
        ))
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data=f"uview:{target.id}"))
    builder.adjust(1)
    await callback.message.edit_text(
        f"📘 Выберите тариф для <b>{_full_name(target)}</b>:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("uenrollok:"), AssistantFilter())
async def enroll_do(callback: CallbackQuery, session, db_user=None):
    _, student_id_s, tariff_id_s = callback.data.split(":")
    target = await _get_target(session, int(student_id_s))
    if not can_manage(db_user, target) or target.role != UserRole.STUDENT:
        await callback.answer("Нет доступа", show_alert=True)
        return
    tariff_id = int(tariff_id_s)
    scope = trainer_scope_id(db_user)

    result = await session.execute(
        select(Tariff).where(Tariff.id == tariff_id, Tariff.trainer_id == scope)
    )
    tariff = result.scalar_one_or_none()
    if tariff is None:
        await callback.answer("Тариф не найден", show_alert=True)
        return

    # Guard against a duplicate active enrollment.
    result = await session.execute(
        select(Enrollment).where(
            Enrollment.student_id == target.id,
            Enrollment.tariff_id == tariff_id,
            Enrollment.is_active == True,
        )
    )
    if result.scalars().first() is not None:
        await callback.answer("Ученик уже записан на этот тариф", show_alert=True)
        return

    enrollment = Enrollment(
        student_id=target.id,
        tariff_id=tariff_id,
        start_date=date.today(),
        is_active=True,
        paid_until=None,
    )
    session.add(enrollment)
    await session.commit()

    # Generate upcoming lessons for the tariff so schedule/attendance fill up.
    from handlers.schedule import ensure_lessons_for_tariff
    created = await ensure_lessons_for_tariff(tariff_id, session, days_ahead=30)

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 К карточке", callback_data=f"uview:{target.id}"))
    await callback.message.edit_text(
        f"✅ <b>{_full_name(target)}</b> записан на тариф «{tariff.name}».\n"
        f"Занятий в расписании на 30 дней вперёд: добавлено {created}.\n\n"
        "Отметьте первую оплату в разделе «💰 Финансы».",
        reply_markup=builder.as_markup(),
    )
    await callback.answer("Записан")
