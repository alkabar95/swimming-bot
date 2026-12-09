"""Database initialization script."""
import asyncio
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from db_models.database import db
from db_models.models import Base


async def init_database():
    """Initialize database tables."""
    print("Initializing database...")
    db.init()
    await db.create_tables()
    print("Database tables created successfully!")
    await db.close()


if __name__ == "__main__":
    asyncio.run(init_database())