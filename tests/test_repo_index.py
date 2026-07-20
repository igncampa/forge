from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base, CodeSymbol
from forge.graph.sync import reindex_project
from forge.index.drift import scan_drift
from forge.index.git_repo import add_repo, sync_repo
from forge.index.search import hybrid_search
from forge.vault.templates import init_project
from sqlalchemy import select


@pytest.mark.asyncio
async def test_index_local_repo_and_drift(tmp_path, monkeypatch):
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

    # sample app repo with one component present, one missing
    app = tmp_path / "app"
    app.mkdir()
    (app / "checkout.py").write_text(
        "class CheckoutPage:\n    pass\n\ndef render():\n    return 1\n",
        encoding="utf-8",
    )

    init_project("demo", with_sample=True, force=True)

    async with factory() as session:
        await reindex_project(session, "demo")
        repo = await add_repo(session, "demo", str(app), name="app", actor="test")
        summary = await sync_repo(session, "demo", repo.id, actor="test")
        assert summary.status == "ready"
        assert summary.files >= 1
        assert summary.symbols >= 2

        names = (
            await session.execute(
                select(CodeSymbol.name).where(CodeSymbol.project_id == "demo")
            )
        ).scalars().all()
        assert "CheckoutPage" in set(names)

        hits = await hybrid_search(session, "demo", "CheckoutPage")
        assert any(h.get("external_key") == "CheckoutPage" for h in hits)

        report = await scan_drift(session, "demo", actor="test")
        # CheckoutApiClient is in blueprint sample but not in code
        missing = [f for f in report.findings if f.check == "component_missing"]
        assert any("CheckoutApiClient" in f.message for f in missing)
        # CheckoutPage should not be missing
        assert not any(f.data.get("component") == "CheckoutPage" for f in missing)

        # second scan should not open duplicates for same fingerprints
        report2 = await scan_drift(session, "demo", actor="test")
        assert report2.alerts_opened == 0

    await engine.dispose()
    await session_mod.dispose_engine()
