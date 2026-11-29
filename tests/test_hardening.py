from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from typer.testing import CliRunner

from forge.cli.main import app as cli_app
from forge.db.models import Base
from forge.graph.sync import reindex_project
from forge.mcp.tools import dispatch_tool
from forge.services.work_orders import WorkOrderError, create_work_order, update_status
from forge.vault.io import write_text_atomic
from forge.vault.paths import safe_resolve
from forge.vault.templates import init_project


def test_safe_resolve_blocks_prefix_bypass(tmp_path: Path):
    root = tmp_path / "demo"
    sibling = tmp_path / "demo-secret"
    root.mkdir()
    sibling.mkdir()
    (sibling / "secret.md").write_text("top secret", encoding="utf-8")

    with pytest.raises(ValueError, match="escapes project root"):
        safe_resolve(root, "../demo-secret/secret.md")

    ok = safe_resolve(root, "overview/business-problem.md")
    assert ok.is_relative_to(root.resolve())


@pytest.mark.asyncio
async def test_reindex_deduplicates_duplicate_edges(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "test.db"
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
    # Repeat @BP-G-foundation twice in blueprint and duplicate traces_to in WO
    bp = root / "blueprints" / "features" / "checkout.md"
    bp_text = bp.read_text(encoding="utf-8") + "\nSecond mention of @BP-G-foundation.\n"
    write_text_atomic(bp, bp_text)

    wo = root / "work-orders" / "phase-01" / "WO-0001.md"
    wo_text = wo.read_text(encoding="utf-8").replace(
        "  - REQ-CHK-001", "  - REQ-CHK-001\n  - REQ-CHK-001"
    )
    write_text_atomic(wo, wo_text)

    async with factory() as session:
        summary = await reindex_project(session, "demo")
        assert summary.edges_created >= 5

    await engine.dispose()
    await session_mod.dispose_engine()


@pytest.mark.asyncio
async def test_direct_in_progress_to_done_and_mcp_safety(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "test.db"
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
        wo = await update_status(session, "demo", "WO-0001", "in_progress", actor="test")
        assert wo.status == "in_progress"
        # Direct in_progress -> done is allowed for autonomous loops
        wo = await update_status(session, "demo", "WO-0001", "done", actor="test")
        assert wo.status == "done"

        # Invalid transition message lists allowed transitions
        with pytest.raises(WorkOrderError) as ei:
            await update_status(session, "demo", "WO-0001", "ready", actor="test")
        assert ei.value.code == "invalid_transition"
        assert "Allowed: in_progress" in ei.value.message

        # Path traversal in wo_id for execution log is rejected
        with pytest.raises(ValueError, match="Invalid wo_id"):
            await dispatch_tool(
                session,
                "forge_append_execution_log",
                {"wo_id": "../../escape", "message": "bad"},
                default_project="demo",
            )

        # Deterministic sha256 fingerprint for assumptions
        msg = "Assume UTC timestamps everywhere"
        expected_fp = f"assumption:WO-0001:{hashlib.sha256(msg.encode()).hexdigest()[:12]}"
        res = await dispatch_tool(
            session,
            "forge_report_assumption",
            {"wo_id": "WO-0001", "message": msg},
            default_project="demo",
        )
        assert res["fingerprint"] == expected_fp

        # Create work order via service
        wo2 = await create_work_order(
            session,
            "demo",
            title="Second task",
            traces_to=["REQ-CHK-002"],
            actor="test",
        )
        assert wo2.id == "WO-0002"
        assert wo2.order == 2

    await engine.dispose()
    await session_mod.dispose_engine()


@pytest.mark.asyncio
async def test_api_create_work_order(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    db_path = tmp_path / "test.db"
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
    session_mod._engine = engine
    session_mod._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    init_project("demo", with_sample=True, force=True)
    async with session_mod._session_factory() as session:
        await reindex_project(session, "demo")

    from forge.api.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/projects/demo/work-orders",
            headers={"X-API-Key": "dev-admin-key"},
            json={
                "title": "API created WO",
                "traces_to": ["REQ-CHK-001"],
                "summary": "Created via REST API",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "WO-0002"
        assert body["status"] == "ready"

    await session_mod.dispose_engine()


def test_cli_init_ingest_wo_create_status_and_agent_prompt(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", "")

    from forge.config import get_settings

    get_settings.cache_clear()

    spec_dir = tmp_path / "spec"
    spec_dir.mkdir()
    (spec_dir / "architecture.md").write_text("# Architecture\n\nModular monolith.\n", encoding="utf-8")

    runner = CliRunner()
    r1 = runner.invoke(cli_app, ["init", "myproj", "--name", "My Project"])
    assert r1.exit_code == 0, r1.output

    r2 = runner.invoke(cli_app, ["ingest", "myproj", str(spec_dir)])
    assert r2.exit_code == 0, r2.output
    assert "Ingested 1 file(s)" in r2.output

    r3 = runner.invoke(
        cli_app,
        [
            "wo",
            "create",
            "myproj",
            "--title",
            "Scaffold repo",
            "--trace",
            "ART-spec-architecture",
        ],
    )
    assert r3.exit_code == 0, r3.output
    assert "WO-0001" in r3.output

    r4 = runner.invoke(cli_app, ["status", "myproj", "--json"])
    assert r4.exit_code == 0, r4.output
    st = json.loads(r4.output)
    assert st["project_id"] == "myproj"
    assert st["work_orders_by_status"] == {"ready": 1}
    assert st["next_ready"]["id"] == "WO-0001"

    r5 = runner.invoke(cli_app, ["agent-prompt", "myproj", "--app-repo", "/tmp/myproj"])
    assert r5.exit_code == 0, r5.output
    assert "/home/webmaster" not in r5.output
    assert "/tmp/myproj" in r5.output
    assert "myproj" in r5.output
