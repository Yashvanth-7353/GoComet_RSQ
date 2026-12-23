"""Async SQLAlchemy engine, session factory and FastAPI DB dependency."""

from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""

# Supabase requires TLS on its PostgreSQL endpoints. asyncpg does not enable
# TLS by default, so pass ssl="require" unless explicitly disabled.
_connect_args: dict[str, object] = {}
if not settings.database_ssl_disable and "sslmode=disable" not in settings.database_url:
    _connect_args["ssl"] = "require"

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
    connect_args=_connect_args,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def check_database_connection() -> None:
    """Run a lightweight query to verify database connectivity."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
