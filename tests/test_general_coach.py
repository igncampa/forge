from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.coach.prompts import load_system_prompt, save_system_prompt
from forge.coach.runtime import apply_session, start_session
from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.vault.templates import init_project

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_modes_and_prompt_override(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 't.db'}")

    from forge.config import get_settings

    get_settings.cache_clear()
    get_settings().ensure_dirs()
    init_project("demo", with_sample=True, force=True)

    text, source = load_system_prompt("demo", "blueprints")
    assert source == "default"
    assert "blueprints" in text.lower() or "Blueprint" in text

    save_system_prompt("demo", "blueprints", "# custom blueprint prompt\n")
    text2, source2 = load_system_prompt("demo", "blueprints")
    assert source2 == "project"
    assert "custom blueprint" in text2


@pytest.mark.asyncio
async def test_feedback_mode_apply(tmp_path, monkeypatch):
    db_path = tmp_path / "t.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")

    from forge.config import get_settings
    from forge.db import session as session_mod
    from forge.services.feedback import list_feedback

    get_settings.cache_clear()
    await session_mod.dispose_engine()
    get_settings().ensure_dirs()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    init_project("demo", with_sample=True, force=True)
    fixture = {
        "action": "ready",
        "feedback": {
            "end_user_email": "site@gc.com",
            "content": "Punch list items take too long to close.",
            "title": "Slow punch close",
        },
        "theme": {"title": "Punch workflow", "brief": "Closing punches is slow", "priority": "high"},
    }

    async with factory() as session:
        await reindex_project(session, "demo")
        s = await start_session(
            "demo",
            "feedback",
            source_text="Closing punches on site is slow and error-prone.",
            skip_questions=True,
            fixture=fixture,
        )
        assert s.phase == "draft_ready"
        result = await apply_session(session, "demo", s.id, actor="test")
        assert result["feedback_number"] == 1
        items = await list_feedback(session, "demo")
        assert len(items) >= 1

    await session_mod.dispose_engine()
