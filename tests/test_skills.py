from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.agents.orchestrator import run_skill
from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.services.work_orders import get_work_order
from forge.vault.templates import init_project


FIXTURE = Path(__file__).parent / "fixtures" / "extract_wos.json"


@pytest.mark.asyncio
async def test_extract_work_orders_fixture_apply(tmp_path, monkeypatch):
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
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    async with factory() as session:
        await reindex_project(session, "demo")
        run = await run_skill(
            session,
            "demo",
            "extract_work_orders",
            {"feature": "FRD-checkout"},
            apply=True,
            fixture=fixture,
            actor="test",
        )
        assert run.status == "succeeded"
        wo = await get_work_order(session, "demo", "WO-0002")
        assert wo is not None
        assert wo.status == "backlog"
        assert "REQ-CHK-002" in wo.traces_to

        # proposal-only does not write WO-0003
        fixture2 = {
            "work_orders": [
                {
                    "id": "WO-0099",
                    "title": "Should not write",
                    "traces_to": ["REQ-CHK-001"],
                    "summary": "x",
                }
            ]
        }
        run2 = await run_skill(
            session,
            "demo",
            "extract_work_orders",
            {},
            apply=False,
            fixture=fixture2,
            actor="test",
        )
        assert run2.status == "succeeded"
        missing = await get_work_order(session, "demo", "WO-0099")
        assert missing is None

    await engine.dispose()
    await session_mod.dispose_engine()
