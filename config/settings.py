from pydantic_settings import BaseSettings
from pydantic import Field, field_validator
from typing import Optional
import os


class Settings(BaseSettings):
    # Bot
    BOT_TOKEN: str = Field(..., description="Telegram Bot Token from BotFather")
    
    # Database
    DATABASE_URL: str = Field(
        default="sqlite+aiosqlite:///./data/bot.db",
        description="Database URL"
    )
    
    # Scheduler
    SCHEDULER_TIMEZONE: str = Field(
        default="Europe/Moscow",
        description="Timezone for scheduler"
    )
    
    # Logging
    LOG_LEVEL: str = Field(
        default="INFO",
        description="Logging level"
    )
    
    # Admin
    ADMIN_TELEGRAM_ID: Optional[int] = Field(
        default=None,
        description="Admin Telegram ID for initial setup"
    )
    
    @field_validator("ADMIN_TELEGRAM_ID", mode="before")
    @classmethod
    def parse_admin_id(cls, v):
        if v is None or v == "":
            return None
        return int(v)

    # Optional proxy for reaching api.telegram.org (useful where Telegram is
    # blocked at the network level, e.g. some ISPs). Leave empty to connect
    # directly. Examples:
    #   socks5://user:pass@host:1080   (needs aiohttp-socks, see requirements)
    #   http://host:3128
    TELEGRAM_PROXY: Optional[str] = Field(
        default=None,
        description="Optional proxy URL for the Telegram API"
    )

    @field_validator("TELEGRAM_PROXY", mode="before")
    @classmethod
    def parse_proxy(cls, v):
        if v is None or str(v).strip() == "":
            return None
        return str(v).strip()
    
    # Reminders
    REMINDER_HOURS_AFTER_LESSON: int = Field(
        default=12,
        description="Hours after lesson to remind about unmarked attendance"
    )
    
    DAILY_DIGEST_HOUR: int = Field(
        default=8,
        description="Hour for daily digest (0-23)"
    )

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


settings = Settings()