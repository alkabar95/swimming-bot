from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from contextlib import asynccontextmanager
from typing import AsyncGenerator
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import os

from config.settings import settings
from db_models.models import Base


def _normalize_db_url(url: str) -> tuple[str, dict]:
    """Make a raw DATABASE_URL usable by the async engine.

    Handles the quirks of managed Postgres (Render/Heroku/Railway):
    * ``postgres://`` / ``postgresql://`` -> ``postgresql+asyncpg://`` (SQLAlchemy
      async needs an explicit driver; the providers hand out the bare scheme).
    * ``?sslmode=require`` and ``channel_binding`` query params -> asyncpg does
      NOT understand libpq's ``sslmode``; it is stripped and translated into a
      ``connect_args={"ssl": True}`` instead.

    Returns ``(normalized_url, connect_args)``. SQLite URLs pass through
    unchanged with empty connect_args.
    """
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]

    connect_args: dict = {}
    if url.startswith("postgresql+asyncpg"):
        parts = urlsplit(url)
        q = dict(parse_qsl(parts.query))
        sslmode = q.pop("sslmode", None)
        q.pop("channel_binding", None)  # libpq-only, asyncpg rejects it
        if sslmode in ("require", "verify-ca", "verify-full"):
            connect_args["ssl"] = True
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))

    return url, connect_args


class Database:
    def __init__(self, database_url: str = None):
        self.database_url = database_url or settings.DATABASE_URL
        self.engine = None
        self.session_factory = None
    
    def init(self):
        """Initialize the database engine and session factory."""
        url, connect_args = _normalize_db_url(self.database_url)

        engine_kwargs = dict(echo=False, future=True, connect_args=connect_args)

        if url.startswith("sqlite"):
            # Create data directory if using SQLite file storage.
            db_path = url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
            db_dir = os.path.dirname(db_path)
            if db_dir:
                os.makedirs(db_dir, exist_ok=True)
        else:
            # Managed Postgres on free tiers drops idle connections; pre_ping
            # revalidates before use and recycle caps connection age so we never
            # hand out a dead socket. Keep the pool small for free plan limits.
            engine_kwargs.update(
                pool_pre_ping=True,
                pool_recycle=300,
                pool_size=5,
                max_overflow=5,
            )

        self.engine = create_async_engine(url, **engine_kwargs)
        self.session_factory = async_sessionmaker(
            self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    
    async def create_tables(self):
        """Create all tables."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def migrate(self):
        """Lightweight idempotent migrations for pre-existing SQLite databases.

        The model made ``users.telegram_id`` a nullable BigInteger (manually
        added roster accounts have no Telegram id yet). Databases created by an
        older build still carry ``telegram_id INTEGER NOT NULL``; SQLite's
        ``create_all`` never alters an existing table, so a staff-added student
        (telegram_id=NULL) hits a NOT NULL violation. Rebuild the table to the
        current schema, copying existing rows. Postgres deploys start from the
        current model and skip this.
        """
        import re
        from sqlalchemy import text
        from db_models.models import User

        if not self.database_url.startswith("sqlite"):
            return

        async with self.engine.begin() as conn:
            ddl = (await conn.execute(text(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
            ))).scalar()
            if not ddl or not re.search(r"telegram_id\s+INTEGER\s+NOT\s+NULL", ddl, re.I):
                return  # already migrated or table absent

            old_cols = [row[1] for row in (
                await conn.exec_driver_sql("PRAGMA table_info(users)")
            ).fetchall()]

            # legacy_alter_table keeps the RENAME from rewriting child-table FK
            # text; foreign_keys off lets us swap the table out safely.
            await conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            await conn.exec_driver_sql("PRAGMA legacy_alter_table=ON")
            await conn.exec_driver_sql("ALTER TABLE users RENAME TO _users_old_mig")
            # Indexes follow the table on RENAME; drop the named ones so the
            # recreated table can re-make them without a name collision.
            idx_names = [r[0] for r in (await conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND tbl_name='_users_old_mig' AND sql IS NOT NULL"
            )).fetchall()]
            for name in idx_names:
                await conn.exec_driver_sql(f'DROP INDEX IF EXISTS "{name}"')
            await conn.run_sync(User.__table__.create)
            common = [c.name for c in User.__table__.columns if c.name in old_cols]
            collist = ", ".join(common)
            await conn.exec_driver_sql(
                f"INSERT INTO users ({collist}) SELECT {collist} FROM _users_old_mig"
            )
            await conn.exec_driver_sql("DROP TABLE _users_old_mig")
            await conn.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
            await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    
    async def drop_tables(self):
        """Drop all tables (use with caution)."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    
    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """Get a database session."""
        if not self.session_factory:
            self.init()
        async with self.session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()
    
    async def close(self):
        """Close the database engine."""
        if self.engine:
            await self.engine.dispose()


# Global database instance
db = Database()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for getting DB session."""
    async with db.session() as session:
        yield session