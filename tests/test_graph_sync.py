from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from forge.db.models import Base, Entity
from forge.graph.query import get_entity_by_key, neighbors
from forge.graph.sync import reindex_project
from forge.vault.templates import init_project
from sqlalchemy import select


@pytest.mark.asyncio
async def test_reindex_sample_project(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")

    from forge.config import get_settings
    from forge.db import session as session_mod

    get_settings.cache_clear()
    await session_mod.dispose_engine()
    get_settings().ensure_dirs()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    init_project("demo", with_sample=True, force=True)

    async with factory() as session:
        summary = await reindex_project(session, "demo")
        assert summary.entities_upserted >= 10
        assert summary.edges_created >= 5

        wo = await get_entity_by_key(session, "demo", "WO-0001")
        assert wo is not None
        assert wo.type == "work_order"

        neigh = await neighbors(session, "demo", wo.id, depth=1)
        keys = {n.entity.external_key for n in neigh}
        assert "REQ-CHK-001" in keys or "BP-F-checkout" in keys

        # idempotent
        summary2 = await reindex_project(session, "demo")
        assert summary2.entities_upserted >= 10

        rows = (
            await session.execute(
                select(Entity).where(Entity.project_id == "demo", Entity.type == "requirement")
            )
        ).scalars().all()
        assert len(rows) == 2

    await engine.dispose()
    await session_mod.dispose_engine()
