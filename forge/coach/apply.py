from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.graph.sync import reindex_project
from forge.services.audit import record_audit
from forge.services.feedback import create_feedback, create_theme, link_feedback_to_theme
from forge.services.work_orders import next_wo_id, render_work_order_markdown
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path, safe_resolve


class ApplyError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


async def apply_draft_payload(
    session_db: AsyncSession,
    project_id: str,
    mode_id: str,
    draft: dict[str, Any],
    *,
    overrides: dict[str, Any] | None = None,
    actor: str = "ui",
) -> dict[str, Any]:
    overrides = overrides or {}
    draft = {**draft, **{k: v for k, v in overrides.items() if v is not None}}

    if mode_id == "requirements":
        return await _apply_frd(session_db, project_id, draft, actor=actor)
    if mode_id == "blueprints":
        return await _apply_files(session_db, project_id, draft, actor=actor, action="coach.apply_blueprints")
    if mode_id == "work_orders":
        return await _apply_work_orders(session_db, project_id, draft, actor=actor)
    if mode_id == "feedback":
        return await _apply_feedback(session_db, project_id, draft, actor=actor)
    if mode_id == "agent":
        return await _apply_agent_brief(session_db, project_id, draft, actor=actor)
    raise ApplyError("unknown_mode", f"No apply handler for mode {mode_id}")


async def _apply_frd(
    session_db: AsyncSession, project_id: str, draft: dict, *, actor: str
) -> dict[str, Any]:
    md = draft.get("frd_markdown") or draft.get("markdown") or ""
    if not str(md).strip():
        raise ApplyError("no_draft", "No FRD markdown to apply")
    rel = draft.get("suggested_path") or draft.get("path") or "requirements/core/FRD.md"
    root = project_path(project_id)
    dest = safe_resolve(root, rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        bak = dest.with_suffix(dest.suffix + f".bak-{stamp}")
        bak.write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
    write_text_atomic(dest, md if str(md).endswith("\n") else str(md) + "\n")
    await reindex_project(session_db, project_id)
    await record_audit(
        session_db,
        project_id=project_id,
        action="coach.apply_frd",
        actor=actor,
        data={"path": rel},
    )
    await session_db.commit()
    return {"kind": "frd", "path": rel}


async def _apply_files(
    session_db: AsyncSession,
    project_id: str,
    draft: dict,
    *,
    actor: str,
    action: str,
) -> dict[str, Any]:
    files = draft.get("files") or draft.get("blueprints") or []
    if not files:
        raise ApplyError("no_draft", "No files to apply")
    root = project_path(project_id)
    written: list[str] = []
    for f in files:
        rel = f.get("path")
        content = f.get("content") or ""
        if not rel or not str(content).strip():
            continue
        dest = safe_resolve(root, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            bak = dest.with_suffix(dest.suffix + f".bak-{stamp}")
            bak.write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
        write_text_atomic(
            dest, content if str(content).endswith("\n") else str(content) + "\n"
        )
        written.append(rel)
    if not written:
        raise ApplyError("empty", "No file content to write")
    await reindex_project(session_db, project_id)
    await record_audit(
        session_db, project_id=project_id, action=action, actor=actor, data={"files": written}
    )
    await session_db.commit()
    return {"kind": "files", "paths": written}


async def _apply_work_orders(
    session_db: AsyncSession, project_id: str, draft: dict, *, actor: str
) -> dict[str, Any]:
    wos = draft.get("work_orders") or []
    if not wos:
        raise ApplyError("no_draft", "No work_orders to apply")
    root = project_path(project_id)
    written: list[dict] = []
    used: set[str] = set()

    def alloc(preferred: str | None) -> str:
        if preferred and preferred not in used:
            existing = (
                list((root / "work-orders").rglob(f"{preferred}.md"))
                if (root / "work-orders").exists()
                else []
            )
            if not existing:
                used.add(preferred)
                return preferred
        wo_id = next_wo_id(root)
        while wo_id in used:
            m = re.search(r"WO-(\d+)", wo_id)
            n = int(m.group(1)) + 1 if m else len(used) + 1
            wo_id = f"WO-{n:04d}"
        used.add(wo_id)
        return wo_id

    for i, wo in enumerate(wos, start=1):
        wo_id = alloc(wo.get("id"))
        phase = int(wo.get("phase") or 1)
        md = render_work_order_markdown(
            wo_id=wo_id,
            title=wo.get("title") or wo_id,
            status=wo.get("status") or "backlog",
            phase=phase,
            order=int(wo.get("order") or i),
            traces_to=list(wo.get("traces_to") or []),
            summary=wo.get("summary") or "",
            in_scope=list(wo.get("in_scope") or []),
            out_of_scope=list(wo.get("out_of_scope") or []),
            implementation_plan=list(wo.get("implementation_plan") or []),
            blueprints=list(wo.get("blueprints") or []),
            requirements_md=wo.get("requirements_md") or "",
        )
        phase_dir = root / "work-orders" / f"phase-{phase:02d}"
        phase_dir.mkdir(parents=True, exist_ok=True)
        path = phase_dir / f"{wo_id}.md"
        write_text_atomic(path, md)
        written.append({"id": wo_id, "path": str(path.relative_to(root))})

    await reindex_project(session_db, project_id)
    await record_audit(
        session_db,
        project_id=project_id,
        action="coach.apply_work_orders",
        actor=actor,
        data={"work_orders": written},
    )
    await session_db.commit()
    return {"kind": "work_orders", "work_orders_written": written}


async def _apply_feedback(
    session_db: AsyncSession, project_id: str, draft: dict, *, actor: str
) -> dict[str, Any]:
    fb = draft.get("feedback") or {}
    content = fb.get("content") or draft.get("content") or ""
    email = fb.get("end_user_email") or fb.get("email") or "coach@local"
    if not str(content).strip():
        raise ApplyError("no_draft", "No feedback content to apply")
    item = await create_feedback(
        session_db,
        project_id,
        end_user_email=str(email),
        content=str(content),
        actor=actor,
    )
    result: dict[str, Any] = {
        "kind": "feedback",
        "feedback_number": item.number,
        "id": f"FB-{item.number}",
    }
    theme_spec = draft.get("theme")
    if theme_spec and theme_spec.get("title"):
        theme = await create_theme(
            session_db,
            project_id,
            title=theme_spec["title"],
            brief=theme_spec.get("brief") or "",
            priority=theme_spec.get("priority") or "medium",
            actor=actor,
        )
        quote = theme_spec.get("quote") or str(content)[:280]
        await link_feedback_to_theme(
            session_db,
            project_id,
            theme_id=theme.id,
            feedback_number=item.number,
            quote=quote,
            actor=actor,
        )
        result["theme"] = {"id": str(theme.id), "number": theme.number, "title": theme.title}
    return result


async def _apply_agent_brief(
    session_db: AsyncSession, project_id: str, draft: dict, *, actor: str
) -> dict[str, Any]:
    content = draft.get("content") or draft.get("agent_prompt") or ""
    if not str(content).strip():
        raise ApplyError("no_draft", "No agent brief content")
    rel = draft.get("path") or ".forge-meta/agent-prompt.md"
    root = project_path(project_id)
    dest = safe_resolve(root, rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(dest, content if str(content).endswith("\n") else str(content) + "\n")
    await record_audit(
        session_db,
        project_id=project_id,
        action="coach.apply_agent_brief",
        actor=actor,
        data={"path": rel},
    )
    await session_db.commit()
    return {"kind": "agent_brief", "path": rel}
