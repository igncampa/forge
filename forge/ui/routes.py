from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.orchestrator import run_skill
from forge.agents.skills_loader import list_skills
from forge.api.deps import get_db
from forge.config import get_settings
from forge.graph import query as gq
from forge.graph.schema import WO_STATUSES
from forge.graph.sync import ensure_project_row, reindex_project
from forge.index.drift import scan_drift
from forge.index.git_repo import RepoError, add_repo, list_repos, sync_repo
from forge.index.search import hybrid_search
from forge.services.cross_search import cross_project_search
from forge.services.feedback import (
    FeedbackError,
    create_theme,
    get_feedback,
    link_feedback_to_theme,
    list_feedback,
    list_themes,
    mark_processed,
)
from forge.services.templates_org import TemplateError, list_org_templates, promote_foundations
from forge.services.work_orders import WorkOrderError, list_work_orders, update_status
from forge.ui.auth import COOKIE_NAME, require_ui_auth, valid_key
from forge.vault.io import read_text, write_text_atomic
from forge.vault.paths import project_path, safe_resolve, validate_project_id
from forge.vault.templates import init_project, load_project_config

UI_ROOT = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(UI_ROOT / "templates"))

router = APIRouter(prefix="/ui", tags=["ui"])


def _flash_redirect(url: str, message: str, kind: str = "ok") -> RedirectResponse:
    resp = RedirectResponse(url, status_code=303)
    # Cookie values must be latin-1; keep flash ASCII-safe.
    safe = message.replace("→", "->").encode("ascii", "replace").decode("ascii")
    resp.set_cookie("forge_flash", f"{kind}|{safe}", max_age=20, httponly=True)
    return resp


def _pop_flash(request: Request) -> dict[str, str] | None:
    raw = request.cookies.get("forge_flash")
    if not raw or "|" not in raw:
        return None
    kind, message = raw.split("|", 1)
    return {"kind": kind, "message": message}


def _ctx(
    request: Request,
    *,
    nav: str = "",
    project_id: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    flash = _pop_flash(request)
    data = {
        "request": request,
        "nav": nav,
        "project_id": project_id,
        "flash": flash,
    }
    data.update(kwargs)
    return data


def _html(request: Request, name: str, status_code: int = 200, **kwargs: Any) -> HTMLResponse:
    ctx = _ctx(request, **kwargs)
    resp = templates.TemplateResponse(request, name, ctx, status_code=status_code)
    if request.cookies.get("forge_flash"):
        resp.delete_cookie("forge_flash")
    return resp


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    if valid_key(request.cookies.get(COOKIE_NAME)):
        return RedirectResponse("/ui/", status_code=303)
    error = "Invalid API key" if request.query_params.get("error") else None
    return templates.TemplateResponse(
        request, "login.html", {"request": request, "error": error}
    )


@router.post("/login")
async def login_submit(api_key: str = Form(...)) -> RedirectResponse:
    if not valid_key(api_key.strip()):
        # re-render via redirect with error is awkward; use 303 to login with query
        return RedirectResponse("/ui/login?error=1", status_code=303)
    resp = RedirectResponse("/ui/", status_code=303)
    resp.set_cookie(COOKIE_NAME, api_key.strip(), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@router.get("/logout")
async def logout() -> RedirectResponse:
    resp = RedirectResponse("/ui/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


@router.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    if request.query_params.get("error"):
        return templates.TemplateResponse(
            request, "login.html", {"request": request, "error": "Invalid API key"}
        )
    projects = await gq.list_projects(session)
    # also include vault-only dirs
    settings = get_settings()
    known = {p.id for p in projects}
    rows = [
        {
            "id": p.id,
            "name": p.name,
            "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        }
        for p in projects
    ]
    if settings.projects_dir.exists():
        for d in sorted(settings.projects_dir.iterdir()):
            if d.is_dir() and d.name not in known and (d / "forge.yaml").exists():
                rows.append({"id": d.name, "name": d.name, "updated_at": None})
    return _html(request, "home.html", nav="home", projects=rows)


@router.post("/projects")
async def create_project_ui(
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    id: str = Form(...),
    name: str = Form(""),
    with_sample: str | None = Form(None),
) -> RedirectResponse:
    try:
        validate_project_id(id)
        root = init_project(
            id, name=name or None, with_sample=bool(with_sample), force=False
        )
        config = load_project_config(root)
        await ensure_project_row(
            session,
            id,
            name=(config.get("project") or {}).get("name") or id,
            config=config,
        )
        await reindex_project(session, id)
    except (ValueError, FileExistsError) as e:
        return _flash_redirect("/ui/", str(e), "err")
    except Exception as e:
        return _flash_redirect("/ui/", f"Created vault but reindex failed: {e}", "err")
    return _flash_redirect(f"/ui/projects/{id}", f"Project {id} created")


@router.get("/projects/{project_id}", response_class=HTMLResponse)
async def overview(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    project = await gq.get_project(session, project_id)
    if project is None and not project_path(project_id).exists():
        return _flash_redirect("/ui/", "Project not found", "err")
    counts = await gq.entity_counts(session, project_id) if project else {}
    wos = await list_work_orders(session, project_id)
    pending = [w for w in wos if w.status in {"ready", "in_progress", "in_review", "blocked"}][:10]
    alerts = await gq.list_alerts(session, project_id, status="open")
    repos = await list_repos(session, project_id)
    return _html(
        request,
        "overview.html",
        nav="overview",
        project_id=project_id,
        project=project or type("P", (), {"name": project_id})(),
        counts=counts,
        pending_wos=pending,
        alert_count=len(alerts),
        repos=repos,
    )


@router.post("/projects/{project_id}/reindex")
async def reindex_ui(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    try:
        summary = await reindex_project(session, project_id)
    except Exception as e:
        return _flash_redirect(f"/ui/projects/{project_id}", f"Reindex failed: {e}", "err")
    return _flash_redirect(
        f"/ui/projects/{project_id}",
        f"Reindexed entities={summary.entities_upserted} edges={summary.edges_created}",
    )


@router.post("/projects/{project_id}/drift")
async def drift_ui(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    report = await scan_drift(session, project_id, actor="ui")
    return _flash_redirect(
        f"/ui/projects/{project_id}/alerts",
        f"Drift scan: {len(report.findings)} findings ({report.error_count} errors)",
    )


async def _entity_list_page(
    request: Request,
    session: AsyncSession,
    project_id: str,
    *,
    types: list[str],
    title: str,
    subtitle: str,
    nav: str,
) -> HTMLResponse:
    all_ents = await gq.list_entities(session, project_id, limit=5000)
    entities = [e for e in all_ents if e.type in types]
    entities.sort(key=lambda e: (e.type, e.external_key))
    return _html(
        request,
        "entity_list.html",
        nav=nav,
        project_id=project_id,
        entities=entities,
        title=title,
        subtitle=subtitle,
    )


@router.get("/projects/{project_id}/requirements", response_class=HTMLResponse)
async def requirements_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    return await _entity_list_page(
        request,
        session,
        project_id,
        types=["overview_doc", "feature_requirement", "requirement", "acceptance_criterion"],
        title="Requirements",
        subtitle="Overview stubs + FRDs. REQ/AC rows are parsed from FRD markdown on reindex.",
        nav="requirements",
    )


@router.post("/projects/{project_id}/requirements/frd")
async def create_frd_ui(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    title: str = Form(...),
    slug: str = Form(""),
    prefix: str = Form(""),
) -> RedirectResponse:
    from forge.vault.templates import create_frd

    try:
        path = create_frd(
            project_id,
            title=title,
            slug=slug or None,
            prefix=prefix or None,
        )
        await reindex_project(session, project_id)
    except FileExistsError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/requirements",
            str(e),
            "err",
        )
    except Exception as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/requirements",
            f"Could not create FRD: {e}",
            "err",
        )
    rel = str(path.relative_to(project_path(project_id)))
    # Open entity by FRD id if possible
    return _flash_redirect(
        f"/ui/projects/{project_id}/requirements",
        f"Created {rel} — edit the FRD (or open feature_requirement in the list). "
        "Add ### REQ- and AC- lines, then Save & reindex on the entity page.",
    )


def _list_req_files(project_id: str) -> list[str]:
    root = project_path(project_id)
    files: list[str] = []
    if not root.exists():
        return files
    for sub in ("requirements", "overview"):
        d = root / sub
        if d.is_dir():
            for p in sorted(d.rglob("*.md")):
                if p.name == ".gitkeep":
                    continue
                files.append(str(p.relative_to(root)))
    return files


def _llm_configured() -> bool:
    s = get_settings()
    return bool(s.llm_api_key and s.llm_base_url)



def _list_coach_source_files(project_id: str) -> list[str]:
    root = project_path(project_id)
    files: list[str] = []
    if not root.exists():
        return files
    for sub in ("requirements", "overview", "blueprints", "work-orders"):
        d = root / sub
        if d.is_dir():
            for p in sorted(d.rglob("*.md")):
                if p.name == ".gitkeep":
                    continue
                files.append(str(p.relative_to(root)))
    return files


def _coach_page(
    request: Request,
    project_id: str,
    *,
    mode: str = "requirements",
    session_view=None,
    pasted_notes: str = "",
    flash=None,
) -> HTMLResponse:
    import json

    from forge.coach.context import list_context_packs
    from forge.coach.modes import list_modes
    from forge.coach.prompts import load_system_prompt
    from forge.coach.session import list_sessions

    try:
        system_prompt, prompt_source = load_system_prompt(project_id, mode)
    except Exception:
        system_prompt, prompt_source = "", "default"

    draft_pretty = ""
    if session_view and session_view.get("draft"):
        draft_pretty = json.dumps(session_view["draft"], indent=2)

    modes = [
        {
            "id": m.id,
            "label": m.label,
            "description": m.description,
            "context_hint": m.context_hint,
        }
        for m in list_modes()
    ]
    return _html(
        request,
        "coach.html",
        nav="coach",
        project_id=project_id,
        modes=modes,
        selected_mode=mode,
        system_prompt=system_prompt,
        prompt_source=prompt_source,
        context_packs=list_context_packs(),
        source_files=_list_coach_source_files(project_id),
        session=session_view,
        pasted_notes=pasted_notes,
        draft_pretty=draft_pretty,
        recent_sessions=list_sessions(project_id)[:12],
        llm_configured=_llm_configured(),
        flash=flash,
    )


@router.get("/projects/{project_id}/coach", response_class=HTMLResponse)
async def coach_hub(
    project_id: str,
    request: Request,
    _key: str = Depends(require_ui_auth),
    mode: str = Query("requirements"),
    session_id: str | None = Query(default=None),
) -> HTMLResponse:
    from forge.coach.runtime import public_view
    from forge.coach.session import load_session

    session_view = None
    if session_id:
        try:
            session_view = public_view(load_session(project_id, session_id))
            mode = session_view.get("mode_id") or mode
        except Exception:
            session_view = None
    return _coach_page(request, project_id, mode=mode, session_view=session_view)


@router.get("/projects/{project_id}/requirements/coach", response_class=HTMLResponse)
async def requirements_coach_redirect(
    project_id: str,
    session_id: str | None = Query(default=None),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    q = f"?mode=requirements"
    if session_id:
        q += f"&session_id={session_id}"
    return RedirectResponse(f"/ui/projects/{project_id}/coach{q}", status_code=303)


@router.post("/projects/{project_id}/coach/start", response_class=HTMLResponse)
async def coach_start_ui(
    project_id: str,
    request: Request,
    _key: str = Depends(require_ui_auth),
    mode_id: str = Form("requirements"),
    source_path: str = Form(""),
    source_text: str = Form(""),
    system_prompt: str = Form(""),
    skip_questions: str | None = Form(None),
) -> HTMLResponse:
    from forge.coach.runtime import CoachError, public_view, start_session

    try:
        s = await start_session(
            project_id,
            mode_id,
            source_path=source_path or None,
            source_text=source_text or None,
            system_prompt_override=system_prompt or None,
            skip_questions=bool(skip_questions),
        )
        view = public_view(s)
        return _coach_page(
            request,
            project_id,
            mode=mode_id,
            session_view=view,
            pasted_notes=source_text,
            flash={"kind": "ok", "message": f"Session started ({s.phase})"},
        )
    except CoachError as e:
        return _coach_page(
            request,
            project_id,
            mode=mode_id,
            pasted_notes=source_text,
            flash={"kind": "err", "message": f"{e.code}: {e.message}"},
        )


@router.post("/projects/{project_id}/coach/prompts/save")
async def coach_prompt_save_ui(
    project_id: str,
    mode_id: str = Form(...),
    text: str = Form(...),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    from forge.coach.prompts import PromptError, save_system_prompt

    try:
        save_system_prompt(project_id, mode_id, text)
    except (PromptError, KeyError) as e:
        msg = getattr(e, "message", str(e))
        return _flash_redirect(f"/ui/projects/{project_id}/coach?mode={mode_id}", msg, "err")
    return _flash_redirect(
        f"/ui/projects/{project_id}/coach?mode={mode_id}",
        f"Saved project prompt for {mode_id}",
    )


@router.post("/projects/{project_id}/coach/prompts/save-from-start")
async def coach_prompt_save_from_start_ui(
    project_id: str,
    mode_id: str = Form("requirements"),
    system_prompt: str = Form(""),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    """Save using the start-form field name `system_prompt` (same textarea as Start)."""
    from forge.coach.prompts import PromptError, save_system_prompt

    try:
        save_system_prompt(project_id, mode_id, system_prompt)
    except (PromptError, KeyError) as e:
        msg = getattr(e, "message", str(e))
        return _flash_redirect(f"/ui/projects/{project_id}/coach?mode={mode_id}", msg, "err")
    return _flash_redirect(
        f"/ui/projects/{project_id}/coach?mode={mode_id}",
        f"Saved project prompt for {mode_id}",
    )


@router.post("/projects/{project_id}/coach/prompts/reset")
async def coach_prompt_reset_ui(
    project_id: str,
    mode_id: str = Form(...),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    from forge.coach.prompts import reset_system_prompt

    try:
        reset_system_prompt(project_id, mode_id)
    except KeyError as e:
        return _flash_redirect(f"/ui/projects/{project_id}/coach?mode={mode_id}", str(e), "err")
    return _flash_redirect(
        f"/ui/projects/{project_id}/coach?mode={mode_id}",
        f"Reset {mode_id} prompt to default",
    )


@router.post("/projects/{project_id}/coach/{session_id}/reply", response_class=HTMLResponse)
async def coach_reply_ui(
    project_id: str,
    session_id: str,
    request: Request,
    _key: str = Depends(require_ui_auth),
    message: str = Form(...),
) -> HTMLResponse:
    from forge.coach.runtime import CoachError, public_view, reply_session
    from forge.coach.session import load_session

    try:
        s = await reply_session(project_id, session_id, message)
        view = public_view(s)
        flash = {"kind": "ok", "message": f"Updated ({s.phase})"}
        mode = s.mode_id
    except CoachError as e:
        try:
            view = public_view(load_session(project_id, session_id))
            mode = view.get("mode_id") or "requirements"
        except Exception:
            view = None
            mode = "requirements"
        flash = {"kind": "err", "message": f"{e.code}: {e.message}"}
    return _coach_page(request, project_id, mode=mode, session_view=view, flash=flash)


@router.post("/projects/{project_id}/coach/{session_id}/apply")
async def coach_apply_ui(
    project_id: str,
    session_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    path: str = Form(""),
    markdown: str = Form(""),
    draft_json: str = Form(""),
) -> RedirectResponse:
    import json

    from forge.coach.runtime import CoachError, apply_session
    from forge.coach.session import load_session

    overrides = {}
    mode = "requirements"
    try:
        cur = load_session(project_id, session_id)
        mode = cur.mode_id
        if draft_json.strip():
            overrides = json.loads(draft_json)
        if path:
            overrides["suggested_path"] = path
            overrides["path"] = path
        if markdown:
            overrides["frd_markdown"] = markdown
        result = await apply_session(
            session, project_id, session_id, overrides=overrides or None, actor="ui"
        )
    except CoachError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/coach?session_id={session_id}&mode={mode}",
            f"{e.code}: {e.message}",
            "err",
        )
    except json.JSONDecodeError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/coach?session_id={session_id}&mode={mode}",
            f"Invalid draft JSON: {e}",
            "err",
        )
    except FileNotFoundError:
        return _flash_redirect(f"/ui/projects/{project_id}/coach", "Session not found", "err")

    msg = f"Applied ({result.get('kind') or 'draft'})"
    if result.get("path"):
        msg += f" → {result['path']}"
    if result.get("paths"):
        msg += f" → {len(result['paths'])} files"
    if result.get("work_orders_written"):
        msg += f" → {len(result['work_orders_written'])} WOs"
    if result.get("feedback_number"):
        msg += f" → FB-{result['feedback_number']}"
    return _flash_redirect(
        f"/ui/projects/{project_id}/coach?session_id={session_id}&mode={mode}",
        msg,
    )


@router.get("/projects/{project_id}/blueprints", response_class=HTMLResponse)
async def blueprints_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    return await _entity_list_page(
        request,
        session,
        project_id,
        types=["foundation_blueprint", "feature_blueprint"],
        title="Blueprints",
        subtitle="Foundation and feature architecture",
        nav="blueprints",
    )


@router.get("/projects/{project_id}/work-orders", response_class=HTMLResponse)
async def work_orders_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    status: str | None = Query(default=None),
) -> HTMLResponse:
    items = await list_work_orders(session, project_id, status=status or None)
    return _html(
        request,
        "work_orders.html",
        nav="work_orders",
        project_id=project_id,
        work_orders=items,
        statuses=sorted(WO_STATUSES),
        status_filter=status or "",
    )


@router.post("/projects/{project_id}/work-orders/{wo_id}/status")
async def wo_status_ui(
    project_id: str,
    wo_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    status: str = Form(...),
    reason: str = Form(""),
) -> RedirectResponse:
    try:
        await update_status(
            session,
            project_id,
            wo_id,
            status,
            actor="ui",
            reason=reason or None,
        )
    except WorkOrderError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/work-orders",
            f"{e.code}: {e.message}",
            "err",
        )
    return _flash_redirect(
        f"/ui/projects/{project_id}/work-orders",
        f"{wo_id} -> {status}",
    )


@router.get("/projects/{project_id}/entities/{external_key}", response_class=HTMLResponse)
async def entity_detail(
    project_id: str,
    external_key: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    ent = await gq.get_entity_by_key(session, project_id, external_key)
    if ent is None:
        return _flash_redirect(f"/ui/projects/{project_id}", "Entity not found", "err")
    neighbors = await gq.neighbors(session, project_id, ent.id, depth=1)
    file_content = ""
    if ent.path:
        try:
            path = safe_resolve(project_path(project_id), ent.path)
            if path.exists():
                file_content = read_text(path)
        except Exception:
            file_content = ent.body_md or ""
    else:
        file_content = ent.body_md or ""

    is_wo = ent.type == "work_order"
    wo_status = (ent.data or {}).get("status") if is_wo else None
    nav = {
        "work_order": "work_orders",
        "feature_blueprint": "blueprints",
        "foundation_blueprint": "blueprints",
        "requirement": "requirements",
        "feature_requirement": "requirements",
        "overview_doc": "requirements",
        "acceptance_criterion": "requirements",
    }.get(ent.type, "overview")

    return _html(
        request,
        "entity_detail.html",
        nav=nav,
        project_id=project_id,
        entity=ent,
        neighbors=neighbors,
        file_content=file_content,
        is_work_order=is_wo,
        wo_status=wo_status,
        statuses=sorted(WO_STATUSES),
    )


@router.post("/projects/{project_id}/entities/{external_key}")
async def entity_save(
    project_id: str,
    external_key: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    content: str = Form(...),
) -> RedirectResponse:
    ent = await gq.get_entity_by_key(session, project_id, external_key)
    if ent is None or not ent.path:
        return _flash_redirect(
            f"/ui/projects/{project_id}",
            "Entity not editable",
            "err",
        )
    try:
        path = safe_resolve(project_path(project_id), ent.path)
        write_text_atomic(path, content)
        await reindex_project(session, project_id)
    except Exception as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/entities/{quote(external_key)}",
            f"Save failed: {e}",
            "err",
        )
    return _flash_redirect(
        f"/ui/projects/{project_id}/entities/{quote(external_key)}",
        "Saved and reindexed",
    )


@router.get("/projects/{project_id}/alerts", response_class=HTMLResponse)
async def alerts_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    status: str = Query("open"),
) -> HTMLResponse:
    alerts = await gq.list_alerts(session, project_id, status=status)
    return _html(
        request,
        "alerts.html",
        nav="alerts",
        project_id=project_id,
        alerts=alerts,
    )


@router.post("/projects/{project_id}/alerts/{alert_id}/resolve")
async def resolve_alert_ui(
    project_id: str,
    alert_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    from datetime import datetime, timezone

    from sqlalchemy import select

    from forge.db.models import Alert
    from forge.services.audit import record_audit

    alert = (
        await session.execute(
            select(Alert).where(Alert.project_id == project_id, Alert.id == alert_id)
        )
    ).scalar_one_or_none()
    if alert is None:
        return _flash_redirect(f"/ui/projects/{project_id}/alerts", "Alert not found", "err")
    alert.status = "resolved"
    alert.resolved_at = datetime.now(timezone.utc)
    await record_audit(
        session,
        project_id=project_id,
        action="alert.resolve",
        actor="ui",
        data={"alert_id": str(alert_id)},
    )
    await session.commit()
    return _flash_redirect(f"/ui/projects/{project_id}/alerts", "Alert resolved")


@router.get("/projects/{project_id}/repos", response_class=HTMLResponse)
async def repos_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    repos = await list_repos(session, project_id)
    return _html(request, "repos.html", nav="repos", project_id=project_id, repos=repos)


@router.post("/projects/{project_id}/repos")
async def repos_add_ui(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    url: str = Form(...),
    name: str = Form(""),
    branch: str = Form("main"),
) -> RedirectResponse:
    try:
        repo = await add_repo(
            session,
            project_id,
            url.strip(),
            branch=branch.strip() or "main",
            name=name.strip() or None,
            actor="ui",
        )
        summary = await sync_repo(session, project_id, repo.id, actor="ui")
    except RepoError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/repos",
            f"{e.code}: {e.message}",
            "err",
        )
    msg = f"Indexed {summary.name}: files={summary.files} symbols={summary.symbols}"
    kind = "ok" if summary.status == "ready" else "err"
    if summary.error:
        msg = f"{msg} · {summary.error}"
    return _flash_redirect(f"/ui/projects/{project_id}/repos", msg, kind)


@router.post("/projects/{project_id}/repos/{repo_id}/sync")
async def repos_sync_ui(
    project_id: str,
    repo_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    try:
        summary = await sync_repo(session, project_id, repo_id, actor="ui")
    except RepoError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/repos",
            f"{e.code}: {e.message}",
            "err",
        )
    return _flash_redirect(
        f"/ui/projects/{project_id}/repos",
        f"Reindexed {summary.name}: symbols={summary.symbols}",
    )


@router.get("/projects/{project_id}/agents", response_class=HTMLResponse)
async def agents_page(
    project_id: str,
    request: Request,
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    skills = list_skills()
    return _html(
        request,
        "agents.html",
        nav="agents",
        project_id=project_id,
        skills=skills,
        last_run=None,
    )


@router.post("/projects/{project_id}/agents/run", response_class=HTMLResponse)
async def agents_run_ui(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    skill: str = Form(...),
    input_json: str = Form("{}"),
    fixture_json: str = Form(""),
    apply: str | None = Form(None),
) -> HTMLResponse:
    skills = list_skills()
    try:
        payload = json.loads(input_json or "{}")
    except json.JSONDecodeError as e:
        return _html(
            request,
            "agents.html",
            nav="agents",
            project_id=project_id,
            skills=skills,
            last_run={
                "id": "—",
                "skill": skill,
                "status": "failed",
                "error": f"Invalid input JSON: {e}",
                "output_pretty": "",
            },
        )
    fixture = None
    if fixture_json.strip():
        try:
            fixture = json.loads(fixture_json)
        except json.JSONDecodeError as e:
            return _html(
                request,
                "agents.html",
                nav="agents",
                project_id=project_id,
                skills=skills,
                last_run={
                    "id": "—",
                    "skill": skill,
                    "status": "failed",
                    "error": f"Invalid fixture JSON: {e}",
                    "output_pretty": "",
                },
            )
    run = await run_skill(
        session,
        project_id,
        skill,
        payload,
        apply=bool(apply),
        fixture=fixture,
        actor="ui",
    )
    return _html(
        request,
        "agents.html",
        nav="agents",
        project_id=project_id,
        skills=skills,
        last_run={
            "id": str(run.id),
            "skill": run.skill,
            "status": run.status,
            "error": run.error,
            "output_pretty": json.dumps(run.output, indent=2),
        },
    )


@router.get("/projects/{project_id}/search", response_class=HTMLResponse)
async def search_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    q: str = Query(""),
) -> HTMLResponse:
    hits = await hybrid_search(session, project_id, q, limit=20) if q.strip() else []
    return _html(
        request,
        "search.html",
        nav="search",
        project_id=project_id,
        q=q,
        hits=hits,
    )


@router.get("/projects/{project_id}/feedback", response_class=HTMLResponse)
async def feedback_page(
    project_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    items = await list_feedback(session, project_id)
    themes = await list_themes(session, project_id)
    return _html(
        request,
        "feedback.html",
        nav="feedback",
        project_id=project_id,
        feedback=items,
        themes=themes,
    )


@router.get("/projects/{project_id}/feedback/{number}", response_class=HTMLResponse)
async def feedback_detail_page(
    project_id: str,
    number: int,
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> HTMLResponse:
    item = await get_feedback(session, project_id, number)
    if item is None:
        return _flash_redirect(f"/ui/projects/{project_id}/feedback", "Not found", "err")
    themes = await list_themes(session, project_id)
    return _html(
        request,
        "feedback_detail.html",
        nav="feedback",
        project_id=project_id,
        item=item,
        themes=themes,
    )


@router.post("/projects/{project_id}/feedback/{number}/processed")
async def feedback_process_ui(
    project_id: str,
    number: int,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
) -> RedirectResponse:
    try:
        await mark_processed(session, project_id, number, actor="ui")
    except FeedbackError as e:
        return _flash_redirect(
            f"/ui/projects/{project_id}/feedback",
            f"{e.code}: {e.message}",
            "err",
        )
    return _flash_redirect(
        f"/ui/projects/{project_id}/feedback/{number}",
        f"FB-{number} processed",
    )


@router.post("/projects/{project_id}/feedback/{number}/link-theme")
async def feedback_link_theme_ui(
    project_id: str,
    number: int,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    theme_id: str = Form(...),
    quote: str = Form(""),
) -> RedirectResponse:
    try:
        await link_feedback_to_theme(
            session,
            project_id,
            theme_id=uuid.UUID(theme_id),
            feedback_number=number,
            quote=quote,
            actor="ui",
        )
    except (FeedbackError, ValueError) as e:
        msg = getattr(e, "message", str(e))
        return _flash_redirect(
            f"/ui/projects/{project_id}/feedback/{number}",
            msg,
            "err",
        )
    return _flash_redirect(
        f"/ui/projects/{project_id}/feedback",
        f"FB-{number} linked to theme",
    )


@router.post("/projects/{project_id}/themes")
async def themes_create_ui(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    title: str = Form(...),
    priority: str = Form("medium"),
) -> RedirectResponse:
    theme = await create_theme(
        session, project_id, title=title, priority=priority, actor="ui"
    )
    return _flash_redirect(
        f"/ui/projects/{project_id}/feedback",
        f"Created TH-{theme.number}",
    )


@router.get("/org", response_class=HTMLResponse)
async def org_page(
    request: Request,
    session: AsyncSession = Depends(get_db),
    _key: str = Depends(require_ui_auth),
    q: str = Query(""),
    from_project: str | None = Query(default=None, alias="from"),
) -> HTMLResponse:
    hits = await cross_project_search(session, q, limit=40) if q.strip() else []
    return _html(
        request,
        "org.html",
        nav="org",
        project_id=from_project,
        templates=list_org_templates(),
        q=q,
        hits=hits,
    )


@router.post("/org/promote")
async def org_promote_ui(
    _key: str = Depends(require_ui_auth),
    project_id: str = Form(...),
    template_id: str = Form(...),
    foundations: str | None = Form(None),
) -> RedirectResponse:
    try:
        if foundations:
            written = promote_foundations(project_id, template_id=template_id)
            msg = f"Promoted foundations to {template_id}: {', '.join(written)}"
        else:
            raise TemplateError("invalid", "Only foundations promote supported in UI for now")
    except TemplateError as e:
        return _flash_redirect(f"/ui/org?from={project_id}", f"{e.code}: {e.message}", "err")
    return _flash_redirect(f"/ui/org?from={project_id}", msg)


def mount_ui(app) -> None:
    """Attach UI router and static files to the FastAPI app."""
    static_dir = UI_ROOT / "static"
    app.mount("/ui/static", StaticFiles(directory=str(static_dir)), name="ui-static")
    app.include_router(router)
