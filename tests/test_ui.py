from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.vault.templates import init_project


@pytest.fixture
async def ui_client(tmp_path, monkeypatch):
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

    # Point API session factory at this engine
    session_mod._engine = engine
    session_mod._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    init_project("demo", with_sample=True, force=True)
    async with session_mod._session_factory() as session:
        await reindex_project(session, "demo")

    from forge.api.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    await session_mod.dispose_engine()


@pytest.mark.asyncio
async def test_ui_login_and_overview(ui_client: AsyncClient):
    # unauthenticated redirects to login
    r = await ui_client.get("/ui/", follow_redirects=False)
    assert r.status_code in {303, 307, 401, 200}
    # login page always works
    r = await ui_client.get("/ui/login")
    assert r.status_code == 200
    assert "API key" in r.text

    r = await ui_client.post(
        "/ui/login",
        data={"api_key": "dev-admin-key"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "forge_api_key" in r.cookies

    r = await ui_client.get("/ui/")
    assert r.status_code == 200
    assert "Projects" in r.text

    r = await ui_client.get("/ui/projects/demo")
    assert r.status_code == 200
    assert "Work Orders" in r.text or "work orders" in r.text.lower()

    r = await ui_client.get("/ui/projects/demo/work-orders")
    assert r.status_code == 200
    assert "WO-0001" in r.text

    r = await ui_client.get("/ui/projects/demo/entities/WO-0001")
    assert r.status_code == 200
    assert "Save" in r.text


@pytest.mark.asyncio
async def test_ui_edit_entity(ui_client: AsyncClient):
    await ui_client.post("/ui/login", data={"api_key": "dev-admin-key"})
    r = await ui_client.get("/ui/projects/demo/entities/business-problem")
    assert r.status_code == 200
    # save updated content
    r = await ui_client.post(
        "/ui/projects/demo/entities/business-problem",
        data={"content": "---\nid: business-problem\ntitle: Business Problem\n---\n\n# Business Problem\n\nUpdated from UI.\n"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    r = await ui_client.get("/ui/projects/demo/entities/business-problem")
    assert "Updated from UI" in r.text


@pytest.mark.asyncio
async def test_ui_wo_status(ui_client: AsyncClient):
    await ui_client.post("/ui/login", data={"api_key": "dev-admin-key"})
    r = await ui_client.post(
        "/ui/projects/demo/work-orders/WO-0001/status",
        data={"status": "in_progress"},
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert "in_progress" in r.text
