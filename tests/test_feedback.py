from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.services.feedback import (
    create_feedback,
    create_theme,
    link_feedback_to_theme,
    list_feedback,
)
from forge.vault.templates import init_project


@pytest.mark.asyncio
async def test_feedback_and_themes(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setenv("FORGE_API_KEYS", "dev-admin-key")

    from forge.config import get_settings
    from forge.db import session as session_mod

    get_settings.cache_clear()
    await session_mod.dispose_engine()
    get_settings().ensure_dirs()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    session_mod._engine = engine
    session_mod._session_factory = factory

    init_project("demo", with_sample=True, force=True)
    async with factory() as session:
        await reindex_project(session, "demo")
        item = await create_feedback(
            session,
            "demo",
            end_user_email="user@example.com",
            content="Checkout button is confusing on mobile.",
        )
        assert item.number == 1
        theme = await create_theme(session, "demo", title="Mobile checkout UX")
        await link_feedback_to_theme(
            session,
            "demo",
            theme_id=theme.id,
            feedback_number=1,
            quote="Checkout button is confusing",
        )
        items = await list_feedback(session, "demo")
        assert items[0].status == "processed"

    from forge.api.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        r = await client.post(
            "/v1/reporting/projects/demo/feedback",
            headers={"X-API-Key": "dev-admin-key"},
            json={
                "end_user_email": "a@b.com",
                "content": "Please add dark mode",
            },
        )
        assert r.status_code == 200
        assert r.json()["feedback_number"] == 2

        r = await client.get(
            "/projects/demo/feedback",
            headers={"X-API-Key": "dev-admin-key"},
        )
        assert r.status_code == 200
        assert len(r.json()) >= 2

    await session_mod.dispose_engine()
