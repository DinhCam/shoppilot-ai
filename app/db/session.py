"""Async SQLAlchemy engine & session management (SQLite default, PostgreSQL ready)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


def normalize_database_url(database_url: str) -> tuple[str, dict]:
    """Normalize SQLite/PostgreSQL URLs and translate sslmode for asyncpg (Supabase/Neon ready)."""
    url = (database_url or "").strip() or "sqlite+aiosqlite:///./shoppilot.db"
    if url.startswith("sqlite"):
        return url, {"check_same_thread": False}

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://") and "+asyncpg" not in url:
        url = "postgresql+asyncpg://" + url.removeprefix("postgresql://")

    parts = urlsplit(url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    connect_args: dict = {}
    filtered_query: list[tuple[str, str]] = []
    for k, v in query_pairs:
        lk = k.lower()
        if lk == "sslmode":
            if v.lower() in {"require", "verify-ca", "verify-full"}:
                connect_args["ssl"] = "require"
        elif lk == "channel_binding":
            continue
        else:
            filtered_query.append((k, v))

    # Supabase pooler requires SSL even when sslmode query param is omitted
    if "supabase.com" in (parts.hostname or "") and "ssl" not in connect_args:
        connect_args["ssl"] = "require"

    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(filtered_query), parts.fragment)
    )
    return clean_url, connect_args


def _create_engine(database_url: str | None = None):
    url, connect_args = normalize_database_url(database_url or get_settings().database_url)
    return create_async_engine(url, echo=False, future=True, connect_args=connect_args)


engine = _create_engine()
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db() -> None:
    """Create all tables if they do not exist."""
    from app.db import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
