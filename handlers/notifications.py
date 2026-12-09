"""Notification settings / control handlers (the 🔔 button).

Trainers can:
* see what the scheduler does and when,
* pull a fresh digest on demand,
* trigger payment-reminder / attendance-reminder passes manually,
* review the last sent notifications.

The heavy lifting lives in ``utils.notifications``; this module is just the
Telegram UI around it.
"""
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder, InlineKeyboardButton
from sqlalchemy import select

from config.settings import settings
from handlers.filters import TrainerFilter
from db_models.models import UserRole, NotificationLog
from utils import notifications as notif


router = Router(name="notifications")


def _menu_kb():
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📊 Прислать сводку сейчас", callback_data="notif:digest"))
    builder.add(InlineKeyboardButton(text="🔔 Разослать напоминания об оплате", callback_data="notif:pay"))
    builder.add(InlineKeyboardButton(text="✅ Напомнить о посещаемости", callback_data="notif:att"))
    builder.add(InlineKeyboardButton(text="🗒 Последние уведомления", callback_data="notif:log"))
    builder.adjust(1)
    return builder.as_markup()


def _menu_text() -> str:
    digest_hour = settings.DAILY_DIGEST_HOUR if settings.DAILY_DIGEST_HOUR is not None else 8
    hours_after = settings.REMINDER_HOURS_AFTER_LESSON or 12
    tz = settings.SCHEDULER_TIMEZONE or "Europe/Moscow"
    return (
        "🔔 <b>Уведомления</b>\n\n"
        f"Часовой пояс: <b>{tz}</b>\n\n"
        "Автоматически (каждый день):\n"
        f"• 🏊 Обновление расписания — 03:00\n"
        f"• 🔔 Напоминания об оплате — {digest_hour:02d}:00\n"
        f"• 📊 Сводка тренеру — {digest_hour:02d}:05\n"
        f"• ✅ Напоминания о посещаемости — 10:00, 15:00, 20:00\n"
        f"   (по занятиям старше {hours_after} ч без отметок)\n\n"
        "Можно запустить вручную:"
    )


@router.message(F.text == "🔔 Уведомления", TrainerFilter())
async def notifications_menu(message: Message, session, db_user=None):
    if db_user is None:
        await message.answer("Пользователь не найден. Отправьте /start.")
        return
    await message.answer(_menu_text(), reply_markup=_menu_kb())


@router.callback_query(F.data == "notif:menu", TrainerFilter())
async def notifications_menu_cb(callback: CallbackQuery, session, db_user=None):
    await callback.message.edit_text(_menu_text(), reply_markup=_menu_kb())
    await callback.answer()


@router.callback_query(F.data == "notif:digest", TrainerFilter())
async def notif_digest(callback: CallbackQuery, session, db_user=None):
    if db_user is None:
        await callback.answer("Пользователь не найден. Отправьте /start.", show_alert=True)
        return
    await callback.answer("Отправляю…")
    ok = await notif.send_digest_now(callback.bot, db_user)
    await callback.message.answer(
        "✅ Сводка отправлена." if ok else "⚠️ Не удалось отправить сводку."
    )


@router.callback_query(F.data == "notif:pay", TrainerFilter())
async def notif_pay(callback: CallbackQuery, session, db_user=None):
    await callback.answer("Рассылаю напоминания…")
    sent = await notif.payment_reminders(callback.bot)
    await callback.message.answer(f"🔔 Напоминаний об оплате отправлено: <b>{sent}</b>.")


@router.callback_query(F.data == "notif:att", TrainerFilter())
async def notif_att(callback: CallbackQuery, session, db_user=None):
    await callback.answer("Проверяю посещаемость…")
    sent = await notif.attendance_reminders(callback.bot)
    if sent:
        await callback.message.answer("✅ Напоминание о посещаемости отправлено.")
    else:
        await callback.message.answer("✅ Непроверенных занятий нет — всё отмечено.")


@router.callback_query(F.data == "notif:log", TrainerFilter())
async def notif_log(callback: CallbackQuery, session, db_user=None):
    rows = (await session.execute(
        select(NotificationLog)
        .where(NotificationLog.user_id == db_user.id)
        .order_by(NotificationLog.sent_at.desc())
        .limit(10)
    )).scalars().all()

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="👉 Назад", callback_data="notif:menu"))

    if not rows:
        await callback.message.edit_text(
            "🗒 <b>Последние уведомления</b>\n\nПока ничего не отправлялось.",
            reply_markup=builder.as_markup(),
        )
        await callback.answer()
        return

    type_ru = {
        "payment_reminder": "🔔 оплата",
        "attendance_reminder": "✅ посещаемость",
        "daily_digest": "📊 сводка",
        "daily_digest_manual": "📊 сводка (вручную)",
    }
    lines = ["🗒 <b>Последние уведомления (вам)</b>\n"]
    for r in rows:
        mark = "✅" if r.success else "⚠️"
        label = type_ru.get(r.type, r.type)
        lines.append(f"{mark} {r.sent_at.strftime('%d.%m %H:%M')} — {label}")
    await callback.message.edit_text("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()
