from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.services.requirements_coach import (
    apply_draft,
    generate_blueprints,
    generate_plan,
    load_session,
    reply_coach,
    start_coach,
)
from forge.services.work_orders import get_work_order
from forge.vault.templates import init_project

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_coach_ask_then_draft_apply(tmp_path, monkeypatch):
    db_path = tmp_path / "t.db"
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

    init_project("demo", with_sample=False, force=True)
    notes = "Need inventory count tool for warehouse staff. Track SKU quantities."

    ask = json.loads((FIX / "coach_ask.json").read_text(encoding="utf-8"))
    draft = json.loads((FIX / "coach_draft.json").read_text(encoding="utf-8"))

    s = await start_coach("demo", source_text=notes, fixture=ask)
    assert s.phase == "collecting"
    assert s.pending_questions

    s2 = await reply_coach(
        "demo",
        s.id,
        "1. Warehouse operators\n2. No barcode scanning in v1",
        fixture=draft,
    )
    assert s2.phase == "draft_ready"
    assert "REQ-CORE-001" in (s2.draft_markdown or "")

    async with factory() as session:
        await reindex_project(session, "demo")
        result = await apply_draft(session, "demo", s2.id, actor="test")
        assert result["path"].endswith("FRD.md")
        root = get_settings().projects_dir / "demo"
        assert (root / result["path"]).exists()
        await reindex_project(session, "demo")

    loaded = load_session("demo", s2.id)
    assert loaded.phase == "applied"

    await session_mod.dispose_engine()


@pytest.mark.asyncio
async def test_generate_plan_apply(tmp_path, monkeypatch):
    db_path = tmp_path / "t.db"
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
    plan_fix = json.loads((FIX / "coach_plan.json").read_text(encoding="utf-8"))

    async with factory() as session:
        await reindex_project(session, "demo")
        result = await generate_plan(
            session,
            "demo",
            include_blueprints=True,
            apply=True,
            fixture=plan_fix,
            actor="test",
        )
        assert result["applied"]
        assert len(result["applied"]["work_orders_written"]) == 2
        wo = await get_work_order(session, "demo", "WO-0100")
        assert wo is not None
        assert "REQ-CORE-001" in wo.traces_to
        root = get_settings().projects_dir / "demo"
        assert (root / "blueprints" / "features" / "core.md").exists()

    await session_mod.dispose_engine()


@pytest.mark.asyncio
async def test_generate_blueprints_only(tmp_path, monkeypatch):
    db_path = tmp_path / "t.db"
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
    bp_fix = json.loads((FIX / "coach_blueprints_only.json").read_text(encoding="utf-8"))

    async with factory() as session:
        await reindex_project(session, "demo")
        result = await generate_blueprints(
            session,
            "demo",
            apply=True,
            fixture=bp_fix,
            actor="test",
        )
        assert result["applied"]
        written = result["applied"]["blueprints_written"]
        assert len(written) == 2
        root = get_settings().projects_dir / "demo"
        assert (root / "blueprints" / "features" / "inventory.md").exists()

    await session_mod.dispose_engine()
