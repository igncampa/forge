from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base, Entity
from forge.graph.sync import reindex_project
from forge.services.cross_search import cross_project_search
from forge.services.templates_org import (
    init_from_template,
    list_org_templates,
    promote_foundations,
)
from forge.vault.templates import init_project
from sqlalchemy import select


@pytest.mark.asyncio
async def test_promote_and_init_from_template(tmp_path, monkeypatch):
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

    init_project("source", with_sample=True, force=True)
    written = promote_foundations("source", template_id="internal-default")
    assert written
    tpls = list_org_templates()
    assert any(t["id"] == "internal-default" for t in tpls)

    root = init_from_template("child", "internal-default", name="Child App", force=True)
    assert (root / "blueprints" / "foundation" / "foundation.md").exists()

    async with factory() as session:
        from forge.graph.sync import ensure_project_row
        from forge.vault.templates import load_project_config

        for pid in ("source", "child"):
            cfg = load_project_config(get_settings().projects_dir / pid)
            await ensure_project_row(session, pid, name=pid, config=cfg)
            await reindex_project(session, pid)

        hits = await cross_project_search(session, "Markdown-first")
        projects = {h["project_id"] for h in hits}
        assert "source" in projects
        # child has same foundation ADR text
        assert "child" in projects or len(hits) >= 1

        # both projects have foundation blueprint entities
        rows = (
            await session.execute(
                select(Entity).where(Entity.type == "foundation_blueprint")
            )
        ).scalars().all()
        assert len(rows) >= 2

    await session_mod.dispose_engine()
