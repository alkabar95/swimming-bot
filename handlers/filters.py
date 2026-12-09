"""Common filters and middleware."""
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, Update
from aiogram.filters import Filter
from typing import Callable, Dict, Any, Awaitable
from sqlalchemy import select

from db_models.database import get_session
from db_models.models import User, UserRole, UserStatus


class RoleFilter(Filter):
    """Filter to check user role."""
    
    def __init__(self, *roles: UserRole):
        self.roles = roles
    
    async def __call__(self, message: Message, session) -> bool:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        return user and user.role in self.roles and user.status == UserStatus.ACTIVE


class TrainerFilter(RoleFilter):
    """Filter for trainer role only."""
    def __init__(self):
        super().__init__(UserRole.TRAINER)


class AssistantFilter(RoleFilter):
    """Filter for assistant role."""
    def __init__(self):
        super().__init__(UserRole.ASSISTANT, UserRole.TRAINER)


class StudentFilter(RoleFilter):
    """Filter for student role."""
    def __init__(self):
        super().__init__(UserRole.STUDENT)


class IsRegisteredFilter(Filter):
    """Filter to check if user is registered and active."""
    
    async def __call__(self, message: Message, session) -> bool:
        result = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = result.scalar_one_or_none()
        return user and user.status == UserStatus.ACTIVE


class IsTrainerExistsFilter(Filter):
    """Filter to check if trainer already exists in system."""
    
    async def __call__(self, session) -> bool:
        result = await session.execute(
            select(User).where(User.role == UserRole.TRAINER, User.status == UserStatus.ACTIVE)
        )
        return result.scalar_one_or_none() is not None


class DatabaseMiddleware(BaseMiddleware):
    """Provide a DB session and the resolved internal User to handlers.

    ``data["session"]`` — the AsyncSession for this update.
    ``data["db_user"]`` — the internal ``User`` row matching the Telegram
    sender (or ``None``). Handlers must use ``db_user.id`` for any FK that
    references ``users.id`` (trainer_id, marked_by_user_id, ...), never the
    raw ``from_user.id`` (which is the Telegram id, a different namespace).
    """

    async def __call__(
        self,
        handler: Callable[[Update, Dict[str, Any]], Awaitable[Any]],
        event: Update,
        data: Dict[str, Any]
    ) -> Any:
        async for session in get_session():
            data["session"] = session
            # Resolve the internal User for this sender.
            db_user = None
            inner = getattr(event, "event", None)
            tg_user = getattr(inner, "from_user", None) if inner is not None else None
            if tg_user is not None:
                result = await session.execute(
                    select(User).where(User.telegram_id == tg_user.id)
                )
                db_user = result.scalar_one_or_none()
            data["db_user"] = db_user
            return await handler(event, data)