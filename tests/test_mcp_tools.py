from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.mcp.tools import dispatch_tool
from forge.vault.templates import init_project


@pytest.mark.asyncio
async def test_mcp_get_next_and_status(tmp_path, monkeypatch):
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
        nxt = await dispatch_tool(
            session,
            "forge_get_next_work_order",
            {},
            default_project="demo",
        )
        assert nxt is not None
        assert nxt["id"] == "WO-0001"
        assert "context" in nxt

        updated = await dispatch_tool(
            session,
            "forge_update_work_order_status",
            {"wo_id": "WO-0001", "status": "in_progress"},
            default_project="demo",
        )
        assert updated["status"] == "in_progress"

        log = await dispatch_tool(
            session,
            "forge_append_execution_log",
            {"wo_id": "WO-0001", "message": "Started implementation"},
            default_project="demo",
        )
        assert log["ok"] is True

        hits = await dispatch_tool(
            session,
            "forge_search_context",
            {"query": "checkout"},
            default_project="demo",
        )
        assert isinstance(hits, list)
        assert len(hits) >= 1

    await engine.dispose()
    await session_mod.dispose_engine()
