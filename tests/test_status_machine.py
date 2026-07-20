from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.services.work_orders import WorkOrderError, update_status
from forge.vault.templates import init_project


@pytest.mark.asyncio
async def test_status_transitions(tmp_path, monkeypatch):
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
        await reindex_project(session, "demo")
        # sample starts ready
        wo = await update_status(session, "demo", "WO-0001", "in_progress", actor="test")
        assert wo.status == "in_progress"
        wo = await update_status(session, "demo", "WO-0001", "in_review", actor="test")
        assert wo.status == "in_review"
        with pytest.raises(WorkOrderError) as ei:
            await update_status(session, "demo", "WO-0001", "ready", actor="test")
        assert ei.value.code == "invalid_transition"
        wo = await update_status(session, "demo", "WO-0001", "done", actor="test")
        assert wo.status == "done"

    await engine.dispose()
    await session_mod.dispose_engine()
