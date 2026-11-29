from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from forge.config import get_settings
from forge.db.bootstrap import ensure_db_ready
from forge.db.session import async_session_factory, dispose_engine
from forge.graph import query as gq
from forge.graph.sync import ensure_project_row, reindex_project
from forge.lint.rules import lint_vault
from forge.vault.paths import project_path, validate_project_id
from forge.vault.templates import init_project, load_project_config

app = typer.Typer(name="forge", help="Forge — internal software factory harness", no_args_is_help=True)
console = Console()


def _run(coro):
    async def _wrapped():
        await ensure_db_ready()
        try:
            return await coro
        finally:
            await dispose_engine()

    return asyncio.run(_wrapped())


@app.callback()
def _root() -> None:
    get_settings().ensure_dirs()


@app.command("init")
def init_cmd(
    project_id: str = typer.Argument(..., help="Project slug"),
    name: Optional[str] = typer.Option(None, "--name", help="Display name"),
    with_sample: bool = typer.Option(False, "--with-sample", help="Include sample FRD/BP/WO"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing vault"),
    from_template: Optional[str] = typer.Option(
        None, "--from-template", help="Org template id to overlay after scaffold"
    ),
) -> None:
    """Create a new project vault."""
    try:
        if from_template:
            from forge.services.templates_org import TemplateError, init_from_template

            try:
                root = init_from_template(
                    project_id, from_template, name=name, force=force
                )
            except TemplateError as e:
                console.print(f"[red]{e.code}: {e.message}[/red]")
                raise typer.Exit(1) from e
        else:
            root = init_project(project_id, name=name, with_sample=with_sample, force=force)
    except (ValueError, FileExistsError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e

    config = load_project_config(root)

    async def _db():
        async with async_session_factory()() as session:
            await ensure_project_row(
                session,
                project_id,
                name=(config.get("project") or {}).get("name") or project_id,
                config=config,
            )
            await reindex_project(session, project_id)

    try:
        _run(_db())
    except Exception as e:
        console.print(f"[yellow]Vault created but DB upsert failed: {e}[/yellow]")
        console.print("Run migrations and `forge reindex` when DB is available.")
    else:
        console.print(f"[green]Created project[/green] {project_id} at {root}")
        console.print("Next: forge lint {0} && forge reindex {0}".format(project_id))


@app.command("lint")
def lint_cmd(
    project_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
    ci: bool = typer.Option(False, "--ci", help="Exit 1 on errors"),
) -> None:
    """Lint vault document structure."""
    validate_project_id(project_id)
    root = project_path(project_id)
    if not root.exists():
        console.print(f"[red]Project not found: {root}[/red]")
        raise typer.Exit(1)
    issues = lint_vault(root)
    if as_json:
        console.print(
            json.dumps(
                [
                    {
                        "code": i.code,
                        "severity": i.severity,
                        "path": i.path,
                        "message": i.message,
                        "entity_key": i.entity_key,
                    }
                    for i in issues
                ],
                indent=2,
            )
        )
    else:
        if not issues:
            console.print("[green]No lint issues[/green]")
        else:
            table = Table("Severity", "Code", "Path", "Message")
            for i in issues:
                color = {"error": "red", "warn": "yellow", "info": "blue"}.get(i.severity, "white")
                table.add_row(f"[{color}]{i.severity}[/{color}]", i.code, i.path, i.message)
            console.print(table)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        raise typer.Exit(1)


@app.command("status")
def status_cmd(
    project_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show project progress: entities, work orders by status, next ready WO, alerts, repos."""
    from forge.index.git_repo import list_repos
    from forge.services.work_orders import get_next_ready, list_work_orders

    validate_project_id(project_id)
    root = project_path(project_id)
    if not root.exists():
        console.print(f"[red]Project not found: {root}[/red]")
        raise typer.Exit(1)

    async def _go():
        async with async_session_factory()() as session:
            proj = await gq.get_project(session, project_id)
            counts = await gq.entity_counts(session, project_id)
            wos = await list_work_orders(session, project_id)
            nxt = await get_next_ready(session, project_id)
            alerts = await gq.list_alerts(session, project_id, status="open")
            repos = await list_repos(session, project_id)
            return proj, counts, wos, nxt, alerts, repos

    proj, counts, wos, nxt, alerts, repos = _run(_go())
    by_status: dict[str, int] = {}
    for w in wos:
        by_status[w.status] = by_status.get(w.status, 0) + 1
    lint_issues = lint_vault(root)
    lint_errors = sum(1 for i in lint_issues if i.severity == "error")
    lint_warns = sum(1 for i in lint_issues if i.severity == "warn")

    payload = {
        "project_id": project_id,
        "name": proj.name if proj else project_id,
        "path": str(root),
        "entity_counts": counts,
        "work_orders_total": len(wos),
        "work_orders_by_status": by_status,
        "next_ready": {"id": nxt.id, "title": nxt.title, "phase": nxt.phase} if nxt else None,
        "open_alerts": len(alerts),
        "lint_errors": lint_errors,
        "lint_warnings": lint_warns,
        "repos": [{"name": r.name, "status": r.status, "files": r.file_count} for r in repos],
    }
    if as_json:
        console.print_json(data=payload)
        return

    console.print(f"[bold]{payload['name']}[/bold] ({project_id}) · {root}")
    console.print(
        f"Work orders: total={len(wos)} · "
        + (", ".join(f"{k}={v}" for k, v in sorted(by_status.items())) or "none")
    )
    if nxt:
        console.print(f"Next ready: [green]{nxt.id}[/green] {nxt.title} (phase {nxt.phase})")
    else:
        console.print("Next ready: [yellow]none[/yellow]")
    console.print(
        f"Entities: {sum(counts.values())} · Open alerts: {len(alerts)} · "
        f"Lint: {lint_errors} errors, {lint_warns} warnings · Repos: {len(repos)}"
    )


@app.command("ingest")
def ingest_cmd(
    project_id: str = typer.Argument(...),
    source_path: Path = typer.Argument(..., help="Local spec file or directory to import"),
    target: str = typer.Option("artifacts/spec", "--target", help="Target directory inside vault"),
) -> None:
    """Import markdown/text specification files into a project vault and reindex."""
    from forge.services.spec_ingest import IngestError, ingest_spec

    async def _go():
        async with async_session_factory()() as session:
            return await ingest_spec(
                session, project_id, source_path, target_dir=target, actor="cli"
            )

    try:
        summary = _run(_go())
    except (IngestError, ValueError) as e:
        msg = getattr(e, "message", str(e))
        console.print(f"[red]{msg}[/red]")
        raise typer.Exit(1) from e
    console.print(
        f"[green]Ingested[/green] {len(summary.files_copied)} file(s) into {project_id}/{summary.target_dir} "
        f"(entities={summary.entities_upserted})"
    )


@app.command("reindex")
def reindex_cmd(project_id: str = typer.Argument(...)) -> None:
    """Parse vault into Postgres knowledge graph."""
    validate_project_id(project_id)

    async def _go():
        async with async_session_factory()() as session:
            return await reindex_project(session, project_id)

    try:
        summary = _run(_go())
    except Exception as e:
        console.print(f"[red]Reindex failed: {e}[/red]")
        raise typer.Exit(1) from e

    console.print(
        f"[green]Reindexed[/green] {summary.project_id}: "
        f"entities={summary.entities_upserted} deleted={summary.entities_deleted} "
        f"edges={summary.edges_created} lint={summary.lint_issues} orphans={summary.orphans}"
    )
    for w in summary.warnings[:20]:
        console.print(f"[yellow]warn:[/yellow] {w}")


graph_app = typer.Typer(help="Inspect knowledge graph")
app.add_typer(graph_app, name="graph")


@graph_app.command("show")
def graph_show(
    project_id: str = typer.Argument(...),
    seed: Optional[str] = typer.Option(None, "--seed", help="External key seed"),
    depth: int = typer.Option(1, "--depth", min=1, max=3),
) -> None:
    validate_project_id(project_id)

    async def _go():
        async with async_session_factory()() as session:
            if not seed:
                ents = await gq.list_entities(session, project_id, limit=50)
                return {"mode": "list", "entities": ents}
            ent = await gq.get_entity_by_key(session, project_id, seed)
            if ent is None:
                return {"mode": "missing"}
            neigh = await gq.neighbors(session, project_id, ent.id, depth=depth)
            return {"mode": "seed", "entity": ent, "neighbors": neigh}

    data = _run(_go())
    if data["mode"] == "missing":
        console.print(f"[red]Entity not found: {seed}[/red]")
        raise typer.Exit(1)
    if data["mode"] == "list":
        table = Table("Type", "Key", "Title")
        for e in data["entities"]:
            table.add_row(e.type, e.external_key, e.title[:60])
        console.print(table)
        return
    ent = data["entity"]
    console.print(f"[bold]{ent.type}[/bold] {ent.external_key} — {ent.title}")
    console.print(f"path: {ent.path}  version: {ent.version}")
    table = Table("Dir", "Edge", "Type", "Key", "Title")
    for n in data["neighbors"]:
        table.add_row(
            n.direction,
            n.edge_type,
            n.entity.type,
            n.entity.external_key,
            n.entity.title[:50],
        )
    console.print(table)


@graph_app.command("orphans")
def graph_orphans(project_id: str = typer.Argument(...)) -> None:
    validate_project_id(project_id)

    async def _go():
        async with async_session_factory()() as session:
            return await gq.orphan_work_orders(session, project_id)

    orphans = _run(_go())
    if not orphans:
        console.print("[green]No orphan work orders[/green]")
        return
    for wo in orphans:
        console.print(f"[yellow]{wo.external_key}[/yellow] {wo.title}")


demo_app = typer.Typer(help="Demo helpers")
app.add_typer(demo_app, name="demo")


@demo_app.command("reset")
def demo_reset() -> None:
    """Reset the demo project vault and reindex."""
    project_id = "demo"
    root = project_path(project_id)
    if root.exists():
        shutil.rmtree(root)
    init_project(project_id, name="Demo Project", with_sample=True, force=True)

    async def _go():
        async with async_session_factory()() as session:
            return await reindex_project(session, project_id)

    try:
        summary = _run(_go())
        console.print(f"[green]Demo ready[/green]: {summary}")
    except Exception as e:
        console.print(f"[yellow]Vault reset; reindex when DB up: {e}[/yellow]")


@app.command("version")
def version_cmd() -> None:
    from forge import __version__

    console.print(__version__)


db_app = typer.Typer(help="Database helpers")
app.add_typer(db_app, name="db")


@db_app.command("init")
def db_init() -> None:
    """Create tables (SQLAlchemy metadata). Prefer alembic for Postgres production."""
    from forge.db.bootstrap import create_all

    async def _go():
        await create_all()

    try:
        _run(_go())
        console.print("[green]Database tables ready[/green]")
    except Exception as e:
        console.print(f"[red]db init failed: {e}[/red]")
        raise typer.Exit(1) from e


wo_app = typer.Typer(help="Work order commands")
app.add_typer(wo_app, name="wo")


@wo_app.command("list")
def wo_list(
    project_id: str = typer.Argument(...),
    status: Optional[str] = typer.Option(None, "--status"),
) -> None:
    from forge.services.work_orders import list_work_orders

    async def _go():
        async with async_session_factory()() as session:
            return await list_work_orders(session, project_id, status=status)

    items = _run(_go())
    table = Table("ID", "Status", "Phase", "Title")
    for i in items:
        table.add_row(i.id, i.status, str(i.phase), i.title[:60])
    console.print(table)


@wo_app.command("status")
def wo_status(
    project_id: str = typer.Argument(...),
    wo_id: str = typer.Argument(...),
    status: str = typer.Argument(...),
    reason: Optional[str] = typer.Option(None, "--reason"),
) -> None:
    from forge.services.work_orders import WorkOrderError, update_status

    async def _go():
        async with async_session_factory()() as session:
            return await update_status(
                session, project_id, wo_id, status, actor="cli", reason=reason
            )

    try:
        wo = _run(_go())
    except WorkOrderError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]{wo.id}[/green] → {wo.status}")


@wo_app.command("create")
def wo_create(
    project_id: str = typer.Argument(...),
    title: str = typer.Option(..., "--title", "-t"),
    status: str = typer.Option("ready", "--status"),
    phase: int = typer.Option(1, "--phase"),
    order: Optional[int] = typer.Option(None, "--order"),
    summary: str = typer.Option("", "--summary"),
    trace: Optional[list[str]] = typer.Option(None, "--trace", help="Entity keys to trace to"),
    wo_id: Optional[str] = typer.Option(None, "--id", help="Optional explicit WO-NNNN"),
) -> None:
    """Create a new work order in the project vault and reindex."""
    from forge.services.work_orders import WorkOrderError, create_work_order

    async def _go():
        async with async_session_factory()() as session:
            return await create_work_order(
                session,
                project_id,
                title=title,
                wo_id=wo_id,
                status=status,
                phase=phase,
                order=order,
                traces_to=list(trace or []),
                summary=summary,
                actor="cli",
            )

    try:
        wo = _run(_go())
    except WorkOrderError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]Created[/green] {wo.id} ({wo.status}) at {wo.path}")


@wo_app.command("next")
def wo_next(
    project_id: str = typer.Argument(...),
    assignee: Optional[str] = typer.Option(None, "--assignee"),
) -> None:
    from forge.services.work_orders import get_next_ready

    async def _go():
        async with async_session_factory()() as session:
            return await get_next_ready(session, project_id, assignee=assignee)

    wo = _run(_go())
    if wo is None:
        console.print("[yellow]No ready work orders[/yellow]")
        raise typer.Exit(0)
    console.print(f"[bold]{wo.id}[/bold] {wo.title} ({wo.status})")


agents_app = typer.Typer(help="Agent skill runs")
app.add_typer(agents_app, name="agents")


@agents_app.command("run")
def agents_run(
    project_id: str = typer.Argument(...),
    skill: str = typer.Argument(...),
    input_json: Optional[str] = typer.Option(None, "--input", help="JSON input object"),
    fixture: Optional[Path] = typer.Option(None, "--fixture", help="JSON fixture file"),
    apply: bool = typer.Option(False, "--apply", help="Apply outputs to vault"),
) -> None:
    from forge.agents.orchestrator import run_skill

    payload = json.loads(input_json) if input_json else {}
    fixture_data = None
    if fixture:
        fixture_data = json.loads(Path(fixture).read_text(encoding="utf-8"))

    async def _go():
        async with async_session_factory()() as session:
            return await run_skill(
                session,
                project_id,
                skill,
                payload,
                apply=apply,
                fixture=fixture_data,
                actor="cli",
            )

    run = _run(_go())
    console.print(f"run={run.id} status={run.status} model={run.model}")
    if run.error:
        console.print(f"[red]{run.error}[/red]")
        raise typer.Exit(1)
    console.print_json(data=run.output)


mcp_app = typer.Typer(help="MCP server / tool calls")
app.add_typer(mcp_app, name="mcp")


@mcp_app.command("serve")
def mcp_serve(
    project: Optional[str] = typer.Option(
        None, "--project", help="Optional default project id (can also pass project_id per tool call)"
    ),
) -> None:
    """Run MCP stdio server for coding agents."""
    from forge.mcp.server import serve_mcp

    if project:
        validate_project_id(project)
    asyncio.run(serve_mcp(project))


@mcp_app.command("call")
def mcp_call(
    project_id: str = typer.Argument(...),
    tool: str = typer.Argument(...),
    args_json: str = typer.Option("{}", "--args"),
) -> None:
    """Call an MCP tool in-process (for testing)."""
    from forge.mcp.tools import dispatch_tool

    arguments = json.loads(args_json)

    async def _go():
        async with async_session_factory()() as session:
            return await dispatch_tool(
                session, tool, arguments, default_project=project_id, actor="cli"
            )

    try:
        result = _run(_go())
    except Exception as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e
    console.print_json(data=result)


repo_app = typer.Typer(help="Codebase repository index")
app.add_typer(repo_app, name="repo")


@repo_app.command("add")
def repo_add(
    project_id: str = typer.Argument(...),
    url: str = typer.Argument(..., help="Git URL or local path"),
    branch: str = typer.Option("main", "--branch"),
    name: Optional[str] = typer.Option(None, "--name"),
    no_sync: bool = typer.Option(False, "--no-sync"),
) -> None:
    from forge.index.git_repo import RepoError, add_repo, sync_repo

    async def _go():
        async with async_session_factory()() as session:
            repo = await add_repo(
                session, project_id, url, branch=branch, name=name, actor="cli"
            )
            summary = None
            if not no_sync:
                summary = await sync_repo(session, project_id, repo.id, actor="cli")
            return repo, summary

    try:
        repo, summary = _run(_go())
    except RepoError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]Added[/green] {repo.name} ({repo.id})")
    if summary:
        console.print(
            f"indexed files={summary.files} symbols={summary.symbols} status={summary.status}"
        )
        if summary.error:
            console.print(f"[red]{summary.error}[/red]")


@repo_app.command("list")
def repo_list(project_id: str = typer.Argument(...)) -> None:
    from forge.index.git_repo import list_repos

    async def _go():
        async with async_session_factory()() as session:
            return await list_repos(session, project_id)

    repos = _run(_go())
    table = Table("Name", "Status", "Files", "Symbols", "URL")
    for r in repos:
        table.add_row(r.name, r.status, str(r.file_count), str(r.symbol_count), r.url[:50])
    console.print(table)


@repo_app.command("sync")
def repo_sync(project_id: str = typer.Argument(...)) -> None:
    from forge.index.git_repo import sync_all_repos

    async def _go():
        async with async_session_factory()() as session:
            return await sync_all_repos(session, project_id, actor="cli")

    for s in _run(_go()):
        color = "green" if s.status == "ready" else "red"
        console.print(
            f"[{color}]{s.name}[/{color}] files={s.files} symbols={s.symbols} status={s.status}"
        )
        if s.error:
            console.print(f"  {s.error}")


@app.command("search")
def search_cmd(
    project_id: str = typer.Argument(...),
    query: str = typer.Argument(...),
    limit: int = typer.Option(8, "--limit"),
) -> None:
    from forge.index.search import hybrid_search

    async def _go():
        async with async_session_factory()() as session:
            return await hybrid_search(session, project_id, query, limit=limit)

    hits = _run(_go())
    table = Table("Source", "Type", "Key", "Path", "Snippet")
    for h in hits:
        table.add_row(
            h.get("source", ""),
            h.get("type", ""),
            str(h.get("external_key", ""))[:24],
            str(h.get("path", ""))[:40],
            str(h.get("snippet", ""))[:50],
        )
    console.print(table)


@app.command("drift")
def drift_cmd(
    project_id: str = typer.Argument(...),
    ci: bool = typer.Option(False, "--ci", help="Exit 1 on error-severity findings"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Scan vault/code drift and sync alerts."""
    from forge.index.drift import scan_drift

    validate_project_id(project_id)

    async def _go():
        async with async_session_factory()() as session:
            return await scan_drift(session, project_id, actor="cli")

    report = _run(_go())
    if as_json:
        console.print_json(
            data={
                "findings": [
                    {
                        "check": f.check,
                        "severity": f.severity,
                        "message": f.message,
                        "entity_key": f.entity_key,
                    }
                    for f in report.findings
                ],
                "error_count": report.error_count,
                "warn_count": report.warn_count,
            }
        )
    else:
        if not report.findings:
            console.print("[green]No drift findings[/green]")
        else:
            table = Table("Sev", "Check", "Entity", "Message")
            for f in report.findings:
                color = {"error": "red", "warn": "yellow", "info": "blue"}.get(f.severity, "white")
                table.add_row(
                    f"[{color}]{f.severity}[/{color}]",
                    f.check,
                    f.entity_key or "",
                    f.message[:80],
                )
            console.print(table)
        console.print(
            f"opened={report.alerts_opened} resolved={report.alerts_resolved} "
            f"errors={report.error_count} warns={report.warn_count}"
        )
    if ci and report.error_count:
        raise typer.Exit(1)


alerts_app = typer.Typer(help="Alert inbox")
app.add_typer(alerts_app, name="alerts")


@alerts_app.command("list")
def alerts_list(
    project_id: str = typer.Argument(...),
    status: str = typer.Option("open", "--status"),
) -> None:
    async def _go():
        async with async_session_factory()() as session:
            return await gq.list_alerts(session, project_id, status=status)

    alerts = _run(_go())
    table = Table("Severity", "Kind", "Message")
    for a in alerts:
        table.add_row(a.severity, a.kind, a.message[:80])
    console.print(table)


@alerts_app.command("resolve")
def alerts_resolve(
    project_id: str = typer.Argument(...),
    alert_id: str = typer.Argument(...),
    note: Optional[str] = typer.Option(None, "--note"),
) -> None:
    from uuid import UUID

    async def _go():
        async with async_session_factory()() as session:
            return await gq.resolve_alert(
                session, project_id, UUID(alert_id), actor="cli", note=note
            )

    alert = _run(_go())
    if alert is None:
        console.print("[red]Alert not found[/red]")
        raise typer.Exit(1)
    console.print(f"[green]Resolved[/green] {alert_id}")


feedback_app = typer.Typer(help="Feedback inbox")
app.add_typer(feedback_app, name="feedback")


@feedback_app.command("list")
def feedback_list(
    project_id: str = typer.Argument(...),
    status: Optional[str] = typer.Option(None, "--status"),
) -> None:
    from forge.services.feedback import list_feedback

    async def _go():
        async with async_session_factory()() as session:
            return await list_feedback(session, project_id, status=status)

    items = _run(_go())
    table = Table("ID", "Status", "Email", "Title")
    for i in items:
        table.add_row(f"FB-{i.number}", i.status, i.end_user_email, i.title[:50])
    console.print(table)


@feedback_app.command("show")
def feedback_show(project_id: str = typer.Argument(...), number: int = typer.Argument(...)) -> None:
    from forge.services.feedback import get_feedback

    async def _go():
        async with async_session_factory()() as session:
            return await get_feedback(session, project_id, number)

    item = _run(_go())
    if item is None:
        console.print("[red]Not found[/red]")
        raise typer.Exit(1)
    console.print(f"[bold]FB-{item.number}[/bold] {item.status} · {item.end_user_email}")
    console.print(item.content)


@feedback_app.command("add")
def feedback_add(
    project_id: str = typer.Argument(...),
    email: str = typer.Option(..., "--email"),
    content: str = typer.Option(..., "--content"),
) -> None:
    from forge.services.feedback import FeedbackError, create_feedback

    async def _go():
        async with async_session_factory()() as session:
            return await create_feedback(
                session, project_id, end_user_email=email, content=content, actor="cli"
            )

    try:
        item = _run(_go())
    except FeedbackError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]Created FB-{item.number}[/green]")


@feedback_app.command("process")
def feedback_process(project_id: str = typer.Argument(...), number: int = typer.Argument(...)) -> None:
    from forge.services.feedback import FeedbackError, mark_processed

    async def _go():
        async with async_session_factory()() as session:
            return await mark_processed(session, project_id, number, actor="cli")

    try:
        item = _run(_go())
    except FeedbackError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]FB-{item.number}[/green] -> {item.status}")


themes_app = typer.Typer(help="Feedback themes")
app.add_typer(themes_app, name="themes")


@themes_app.command("list")
def themes_list(project_id: str = typer.Argument(...)) -> None:
    from forge.services.feedback import list_themes

    async def _go():
        async with async_session_factory()() as session:
            return await list_themes(session, project_id)

    themes = _run(_go())
    table = Table("Key", "Priority", "Status", "Title", "WOs")
    for t in themes:
        table.add_row(
            f"TH-{t.number}",
            t.priority,
            t.status,
            t.title[:40],
            ",".join(t.linked_work_orders or []),
        )
    console.print(table)


@themes_app.command("create")
def themes_create(
    project_id: str = typer.Argument(...),
    title: str = typer.Option(..., "--title"),
    priority: str = typer.Option("medium", "--priority"),
    brief: str = typer.Option("", "--brief"),
) -> None:
    from forge.services.feedback import create_theme

    async def _go():
        async with async_session_factory()() as session:
            return await create_theme(
                session, project_id, title=title, priority=priority, brief=brief, actor="cli"
            )

    theme = _run(_go())
    console.print(f"[green]TH-{theme.number}[/green] {theme.title}")


@themes_app.command("link-feedback")
def themes_link_fb(
    project_id: str = typer.Argument(...),
    theme_id: str = typer.Argument(..., help="Theme UUID"),
    feedback_number: int = typer.Option(..., "--fb"),
    quote: str = typer.Option("", "--quote"),
) -> None:
    from uuid import UUID

    from forge.services.feedback import FeedbackError, link_feedback_to_theme

    async def _go():
        async with async_session_factory()() as session:
            return await link_feedback_to_theme(
                session,
                project_id,
                theme_id=UUID(theme_id),
                feedback_number=feedback_number,
                quote=quote,
                actor="cli",
            )

    try:
        ev = _run(_go())
    except FeedbackError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]Linked[/green] quote={ev.quote[:60]}")


@themes_app.command("link-wo")
def themes_link_wo(
    project_id: str = typer.Argument(...),
    theme_id: str = typer.Argument(...),
    wo_id: str = typer.Option(..., "--wo"),
) -> None:
    from uuid import UUID

    from forge.services.feedback import FeedbackError, link_theme_work_order

    async def _go():
        async with async_session_factory()() as session:
            return await link_theme_work_order(
                session, project_id, UUID(theme_id), wo_id, actor="cli"
            )

    try:
        theme = _run(_go())
    except FeedbackError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]TH-{theme.number}[/green] WOs={theme.linked_work_orders}")


tpl_app = typer.Typer(help="Org-level templates")
app.add_typer(tpl_app, name="templates")


@tpl_app.command("list")
def templates_list() -> None:
    from forge.services.templates_org import list_org_templates

    rows = list_org_templates()
    if not rows:
        console.print("[yellow]No org templates yet[/yellow]")
        return
    table = Table("ID", "Files", "Path")
    for r in rows:
        table.add_row(r["id"], str(r["files"]), r["path"])
    console.print(table)


@tpl_app.command("promote")
def templates_promote(
    project_id: str = typer.Argument(...),
    template_id: str = typer.Argument(...),
    path: Optional[str] = typer.Option(None, "--path", help="Relative vault path"),
    foundations: bool = typer.Option(False, "--foundations", help="Promote foundation pack"),
) -> None:
    from forge.services.templates_org import TemplateError, promote_foundations, promote_path

    try:
        if foundations:
            written = promote_foundations(project_id, template_id=template_id)
            console.print(f"[green]Promoted foundations[/green] -> {template_id}: {written}")
        else:
            if not path:
                console.print("[red]--path is required unless --foundations[/red]")
                raise typer.Exit(1)
            dest = promote_path(project_id, path, template_id=template_id)
            console.print(f"[green]Promoted[/green] {path} -> {dest}")
    except TemplateError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e


@app.command("org-search")
def org_search_cmd(
    query: str = typer.Argument(...),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Search blueprints/requirements across all projects."""
    from forge.services.cross_search import cross_project_search

    async def _go():
        async with async_session_factory()() as session:
            return await cross_project_search(session, query, limit=limit)

    hits = _run(_go())
    table = Table("Project", "Type", "Key", "Title", "Snippet")
    for h in hits:
        table.add_row(
            h["project_id"],
            h["type"],
            h["external_key"][:24],
            h["title"][:30],
            (h.get("snippet") or "")[:40].replace("\n", " "),
        )
    console.print(table)


@app.command("frd")
def frd_create_cmd(
    project_id: str = typer.Argument(...),
    title: str = typer.Option(..., "--title", "-t"),
    slug: Optional[str] = typer.Option(None, "--slug"),
    prefix: Optional[str] = typer.Option(None, "--prefix"),
) -> None:
    """Create a new Feature Requirements Document (REQ/AC go inside this file)."""
    from forge.vault.templates import create_frd

    try:
        path = create_frd(project_id, title=title, slug=slug, prefix=prefix)
    except (FileExistsError, FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e

    async def _go():
        async with async_session_factory()() as session:
            return await reindex_project(session, project_id)

    try:
        _run(_go())
    except Exception as e:
        console.print(f"[yellow]FRD written but reindex failed: {e}[/yellow]")
    console.print(f"[green]Created[/green] {path}")
    console.print("Edit the file: add ### REQ-… headings and AC-… bullets, then forge reindex")


@app.command("agent-prompt")
def agent_prompt_cmd(
    project_id: str = typer.Argument(..., help="Forge project id"),
    app_repo: str = typer.Option(
        "/path/to/your/app/repo",
        "--app-repo",
        help="Absolute path where the agent should write code",
    ),
) -> None:
    """Print the autonomous drain-the-queue prompt for a coding agent."""
    settings = get_settings()
    tpl = settings.templates_dir / "agent-autonomous-loop.md"
    if not tpl.exists():
        console.print(f"[red]Missing template: {tpl}[/red]")
        raise typer.Exit(1)
    forge_bin = Path(sys.executable).parent / "forge"
    bin_str = str(forge_bin) if forge_bin.exists() else f"{sys.executable} -m forge"
    text = tpl.read_text(encoding="utf-8")
    text = text.replace("PROJECT_ID", project_id)
    text = text.replace("APP_REPO_PATH", app_repo)
    text = text.replace("FORGE_HOME_PATH", str(settings.package_root))
    text = text.replace("FORGE_DATA_PATH", str(settings.data_dir.resolve()))
    text = text.replace("FORGE_BIN_PATH", bin_str)
    console.print(text)


coach_app = typer.Typer(help="Requirements coach (clarify + generate plan)")
app.add_typer(coach_app, name="coach")


@coach_app.command("modes")
def coach_modes() -> None:
    from forge.coach.runtime import modes_public

    for m in modes_public():
        console.print(f"[bold]{m['id']}[/bold] — {m['label']}: {m['description']}")


@coach_app.command("review")
def coach_review(
    project_id: str = typer.Argument(...),
    mode: str = typer.Option("requirements", "--mode", "-m"),
    source_path: Optional[str] = typer.Option(None, "--path"),
    skip_questions: bool = typer.Option(False, "--skip-questions"),
    fixture: Optional[Path] = typer.Option(None, "--fixture"),
    system_prompt_file: Optional[Path] = typer.Option(
        None, "--system-prompt-file", help="Override system prompt from file"
    ),
) -> None:
    """Start a coach session for a mode (requirements|blueprints|work_orders|feedback|agent)."""
    from forge.coach.runtime import CoachError, public_view, start_session

    fix = json.loads(fixture.read_text(encoding="utf-8")) if fixture else None
    if fix and fix.get("action") == "draft":
        fix = {**fix, "action": "ready"}
    override = (
        system_prompt_file.read_text(encoding="utf-8") if system_prompt_file else None
    )

    async def _go():
        return await start_session(
            project_id,
            mode,
            source_path=source_path,
            system_prompt_override=override,
            skip_questions=skip_questions,
            fixture=fix,
        )

    try:
        s = _run(_go())
    except CoachError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    view = public_view(s)
    console.print(f"session={s.id} mode={s.mode_id} phase={s.phase}")
    for m in view["messages"][-3:]:
        console.print(f"[bold]{m['role']}[/bold]: {m['content'][:500]}")
    if s.draft:
        console.print(f"\n[green]Draft ready[/green] kind={s.draft.get('kind')}")
        console.print(f"Apply with: forge coach apply {project_id} {s.id}")


@coach_app.command("reply")
def coach_reply_cmd(
    project_id: str = typer.Argument(...),
    session_id: str = typer.Argument(...),
    message: str = typer.Option(..., "--message", "-m"),
    fixture: Optional[Path] = typer.Option(None, "--fixture"),
) -> None:
    from forge.coach.runtime import CoachError, public_view, reply_session

    fix = json.loads(fixture.read_text(encoding="utf-8")) if fixture else None
    if fix and fix.get("action") == "draft":
        fix = {**fix, "action": "ready"}

    async def _go():
        return await reply_session(project_id, session_id, message, fixture=fix)

    try:
        s = _run(_go())
    except CoachError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"phase={s.phase}")
    console.print(public_view(s)["messages"][-1]["content"][:800])


@coach_app.command("apply")
def coach_apply_cmd(
    project_id: str = typer.Argument(...),
    session_id: str = typer.Argument(...),
    path: Optional[str] = typer.Option(None, "--path"),
) -> None:
    from forge.coach.runtime import CoachError, apply_session

    async def _go():
        async with async_session_factory()() as session:
            overrides = {"suggested_path": path, "path": path} if path else None
            return await apply_session(
                session, project_id, session_id, overrides=overrides, actor="cli"
            )

    try:
        result = _run(_go())
    except CoachError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print(f"[green]Applied[/green] {result}")


@coach_app.command("prompt")
def coach_prompt_cmd(
    project_id: str = typer.Argument(...),
    mode: str = typer.Argument("requirements"),
    save_file: Optional[Path] = typer.Option(None, "--save-from", help="Save file contents as project prompt"),
    reset: bool = typer.Option(False, "--reset"),
) -> None:
    """Show or save/reset the system prompt for a coach mode."""
    from forge.coach.prompts import PromptError, load_system_prompt, reset_system_prompt, save_system_prompt

    try:
        if reset:
            reset_system_prompt(project_id, mode)
            console.print(f"[green]Reset[/green] {mode} to default")
            return
        if save_file:
            save_system_prompt(project_id, mode, save_file.read_text(encoding="utf-8"))
            console.print(f"[green]Saved[/green] project prompt for {mode}")
            return
        text, source = load_system_prompt(project_id, mode)
        console.print(f"# mode={mode} source={source}\n")
        console.print(text)
    except (PromptError, KeyError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e


@coach_app.command("generate-plan")
def coach_generate_cmd(
    project_id: str = typer.Argument(...),
    source_path: Optional[str] = typer.Option(None, "--path"),
    include_blueprints: bool = typer.Option(False, "--blueprints"),
    apply: bool = typer.Option(False, "--apply"),
    fixture: Optional[Path] = typer.Option(None, "--fixture"),
) -> None:
    from forge.services.requirements_coach import CoachError, generate_plan

    fix = json.loads(fixture.read_text(encoding="utf-8")) if fixture else None

    async def _go():
        async with async_session_factory()() as session:
            return await generate_plan(
                session,
                project_id,
                source_path=source_path,
                include_blueprints=include_blueprints,
                apply=apply,
                fixture=fix,
                actor="cli",
            )

    try:
        result = _run(_go())
    except CoachError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print_json(data=result)


@coach_app.command("generate-blueprints")
def coach_generate_blueprints_cmd(
    project_id: str = typer.Argument(...),
    source_path: Optional[str] = typer.Option(None, "--path"),
    apply: bool = typer.Option(False, "--apply"),
    fixture: Optional[Path] = typer.Option(None, "--fixture"),
) -> None:
    """Draft foundation + feature blueprints from requirements (no work orders)."""
    from forge.services.requirements_coach import CoachError, generate_blueprints

    fix = json.loads(fixture.read_text(encoding="utf-8")) if fixture else None

    async def _go():
        async with async_session_factory()() as session:
            return await generate_blueprints(
                session,
                project_id,
                source_path=source_path,
                apply=apply,
                fixture=fix,
                actor="cli",
            )

    try:
        result = _run(_go())
    except CoachError as e:
        console.print(f"[red]{e.code}: {e.message}[/red]")
        raise typer.Exit(1) from e
    console.print_json(data=result)


if __name__ == "__main__":
    app()
