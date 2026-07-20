"""Create tables without Alembic (useful for SQLite local dev)."""

from __future__ import annotations

from forge.db.models import Base
from forge.db.session import get_engine


async def create_all() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
