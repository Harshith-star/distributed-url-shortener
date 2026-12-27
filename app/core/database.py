
"""
Async database engine and session management.

ENGINE:
- One engine per application process.
- Owns the database connection pool.

SESSION:
- One AsyncSession per request.
- Tracks ORM objects and manages transactions.

POOL:
- pool_size: persistent connections.
- max_overflow: additional temporary connections.
- pool_timeout: maximum wait for an available connection.
- pool_recycle: connection recycling interval.
- pool_pre_ping: checks connection health before checkout.
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    """
    Base class inherited by all SQLAlchemy ORM models.

    Alembic manages schema migrations.
    We do not use metadata.create_all() for production schema changes.
    """
    pass


# --------------------------------------------------
# 1. DATABASE ENGINE
# --------------------------------------------------

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=not settings.is_production,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_timeout=settings.DB_POOL_TIMEOUT,
    pool_recycle=settings.DB_POOL_RECYCLE,
    pool_pre_ping=True,
)


# --------------------------------------------------
# 2. SESSION FACTORY
# --------------------------------------------------

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


# --------------------------------------------------
# 3. FASTAPI DATABASE DEPENDENCY
# --------------------------------------------------

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Provides one database session per request.

    Rolls back an unfinished transaction if an exception occurs.
    The async context manager closes the session automatically.
    """

    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


# --------------------------------------------------
# 4. ENGINE SHUTDOWN
# --------------------------------------------------

async def close_db() -> None:
    """
    Dispose of the connection pool during application shutdown.
    """

    await engine.dispose()
