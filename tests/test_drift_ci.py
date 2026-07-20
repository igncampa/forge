from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.index.drift import scan_drift
from forge.vault.io import write_text_atomic
from forge.vault.templates import init_project


@pytest.mark.asyncio
async def test_stale_trace_is_error(tmp_path, monkeypatch):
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

    root = init_project("demo", with_sample=True, force=True)
    # break traces_to
    wo = root / "work-orders" / "phase-01" / "WO-0001.md"
    text = wo.read_text(encoding="utf-8")
    text = text.replace("REQ-CHK-001", "REQ-DOES-NOT-EXIST")
    write_text_atomic(wo, text)

    async with factory() as session:
        await reindex_project(session, "demo")
        report = await scan_drift(session, "demo")
        assert report.error_count >= 1
        assert any(f.check == "wo_stale_trace" for f in report.findings)

    await engine.dispose()
    await session_mod.dispose_engine()
