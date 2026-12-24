"""Pytest fixtures providing isolated in-memory SQLite DB and FastAPI test client."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.ai.gemini_client import gemini_service
from app.core.config import get_settings
from app.db.seed import seed_initial_data
from app.db.session import Base, get_db
from app.main import create_app


@pytest.fixture(autouse=True)
def _disable_live_gemini_in_unit_tests(monkeypatch: pytest.MonkeyPatch):
    """Keep pytest deterministic, fast, and $0 even when .env has a live GEMINI_API_KEY."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    gemini_service._client = None
    gemini_service._beta_client = None
    yield
    get_settings.cache_clear()
    gemini_service._client = None
    gemini_service._beta_client = None


@pytest.fixture
async def db_session() -> AsyncSession:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        await seed_initial_data(session)
        yield session
    await engine.dispose()


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncClient:
    app = create_app()

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
