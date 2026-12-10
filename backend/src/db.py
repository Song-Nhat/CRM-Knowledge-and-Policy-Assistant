"""Database engine, session factory, Base model."""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.config import settings


def _build_engine_kwargs(database_url: str) -> dict[str, Any]:
    """Build dialect-safe SQLAlchemy async engine kwargs with bounded PG connect timeout."""
    kwargs: dict[str, Any] = {"echo": settings.SQL_ECHO}
    lowered = database_url.strip().lower()
    if not lowered.startswith("sqlite"):
        kwargs["pool_size"] = settings.DATABASE_POOL_SIZE
    if lowered.startswith("postgresql+asyncpg"):
        kwargs["connect_args"] = {"timeout": 2}
    return kwargs


engine = create_async_engine(
    settings.DATABASE_URL,
    **_build_engine_kwargs(settings.DATABASE_URL),
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Base SQLAlchemy 2.0 declarative class for CKPA ORM models."""


class TimestampMixin:
    """UTC-aware database timestamps rendered in Asia/Ho_Chi_Minh at the API layer."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


async def get_db():
    """Yield an async SQLAlchemy session per request, rolling back on unhandled errors."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
