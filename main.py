"""Main bot file."""
import asyncio
import logging
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config.settings import settings
from db_models.database import db
from handlers.start import router as start_router
from handlers.tariffs import router as tariffs_router
from handlers.schedule import router as schedule_router
from handlers.finance import router as finance_router
from handlers.dashboard import router as dashboard_router
from handlers.users import router as users_router
from handlers.notifications import router as notifications_router
from handlers.reports import router as reports_router
from handlers.filters import DatabaseMiddleware
from utils.notifications import setup_scheduler


async def main():
    # Configure logging
    logging.basicConfig(
        level=settings.LOG_LEVEL,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stdout
    )
    logger = logging.getLogger(__name__)
    
    # Initialize database
    logger.info("Initializing database...")
    db.init()
    await db.create_tables()
    await db.migrate()
    logger.info("Database initialized")
    
    # Initialize bot. If a proxy is configured (e.g. where api.telegram.org is
    # blocked at the network level), route the Telegram session through it;
    # otherwise connect directly.
    bot_session = None
    if settings.TELEGRAM_PROXY:
        from aiogram.client.session.aiohttp import AiohttpSession
        bot_session = AiohttpSession(proxy=settings.TELEGRAM_PROXY)
        logger.info("Using Telegram proxy: %s", settings.TELEGRAM_PROXY)

    bot = Bot(
        token=settings.BOT_TOKEN,
        session=bot_session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
    
    # Initialize dispatcher
    dp = Dispatcher(storage=MemoryStorage())
    
    # Register middleware
    dp.update.outer_middleware(DatabaseMiddleware())
    
    # Register routers
    dp.include_router(start_router)
    dp.include_router(tariffs_router)
    dp.include_router(schedule_router)
    dp.include_router(finance_router)
    dp.include_router(users_router)
    dp.include_router(notifications_router)
    dp.include_router(reports_router)
    dp.include_router(dashboard_router)
    
    # Start background scheduler (payment/attendance reminders, digest, lessons)
    scheduler = setup_scheduler(bot)
    
    # Start polling
    logger.info("Starting bot...")
    try:
        await dp.start_polling(bot, skip_updates=True)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())