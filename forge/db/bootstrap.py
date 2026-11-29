"""Create tables without Alembic (used for SQLite local dev and tests)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from forge.config import get_settings
from forge.db.models import Base
from forge.db.session import get_engine

_bootstrapped_engines: set[int] = set()


async def create_all() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    _bootstrapped_engines.add(id(engine))


async def ensure_db_ready(engine: AsyncEngine | None = None) -> None:
    """Ensure SQLite database tables exist once per engine lifetime."""
    settings = get_settings()
    settings.ensure_dirs()
    eng = engine or get_engine()
    if id(eng) in _bootstrapped_engines:
        return
    if settings.database_url.startswith("sqlite"):
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        _bootstrapped_engines.add(id(eng))


def reset_bootstrap_cache() -> None:
    _bootstrapped_engines.clear()
