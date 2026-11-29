from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import Entity
from forge.graph.schema import WO_STATUSES, WO_TRANSITIONS
from forge.graph.sync import reindex_project
from forge.services.audit import record_audit
from forge.vault.io import load_frontmatter, write_frontmatter, write_text_atomic
from forge.vault.paths import project_path, safe_resolve
from forge.vault.templates import load_project_config

WO_NUM_RE = re.compile(r"WO-(\d+)", re.IGNORECASE)


class WorkOrderError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class WorkOrderView:
    id: str
    title: str
    status: str
    phase: int | None
    order: int | None
    assignees: list
    traces_to: list
    path: str | None
    body_md: str
    data: dict


def _require_trace(config: dict) -> bool:
    return bool((config.get("policies") or {}).get("require_wo_trace"))


async def list_work_orders(
    session: AsyncSession,
    project_id: str,
    *,
    status: str | None = None,
    phase: int | None = None,
    assignee: str | None = None,
) -> list[WorkOrderView]:
    stmt = select(Entity).where(Entity.project_id == project_id, Entity.type == "work_order")
    rows = list((await session.execute(stmt)).scalars().all())
    views = [_to_view(e) for e in rows]
    if status:
        views = [v for v in views if v.status == status]
    if phase is not None:
        views = [v for v in views if v.phase == phase]
    if assignee:
        views = [v for v in views if assignee in (v.assignees or [])]
    views.sort(key=lambda v: (v.phase or 999, v.order or 999, v.id))
    return views


async def get_work_order(session: AsyncSession, project_id: str, wo_id: str) -> WorkOrderView | None:
    ent = (
        await session.execute(
            select(Entity).where(
                Entity.project_id == project_id,
                Entity.type == "work_order",
                Entity.external_key == wo_id,
            )
        )
    ).scalar_one_or_none()
    return _to_view(ent) if ent else None


async def get_next_ready(
    session: AsyncSession,
    project_id: str,
    *,
    assignee: str | None = None,
) -> WorkOrderView | None:
    ready = await list_work_orders(session, project_id, status="ready", assignee=assignee)
    if ready:
        return ready[0]
    if assignee:
        # fallback: any ready unassigned or assigned
        ready = await list_work_orders(session, project_id, status="ready")
        return ready[0] if ready else None
    return None


async def update_status(
    session: AsyncSession,
    project_id: str,
    wo_id: str,
    new_status: str,
    *,
    actor: str = "system",
    reason: str | None = None,
) -> WorkOrderView:
    if new_status not in WO_STATUSES:
        raise WorkOrderError("invalid_status", f"Unknown status '{new_status}'")

    root = project_path(project_id)
    config = load_project_config(root)
    ent = (
        await session.execute(
            select(Entity).where(
                Entity.project_id == project_id,
                Entity.type == "work_order",
                Entity.external_key == wo_id,
            )
        )
    ).scalar_one_or_none()
    if ent is None or not ent.path:
        raise WorkOrderError("not_found", f"Work order {wo_id} not found")

    current = str((ent.data or {}).get("status") or "backlog")
    allowed = WO_TRANSITIONS.get(current, set())
    if new_status not in allowed:
        allowed_str = ", ".join(sorted(allowed)) or "none"
        raise WorkOrderError(
            "invalid_transition",
            f"Cannot transition {wo_id} from '{current}' to '{new_status}'. Allowed: {allowed_str}",
        )

    if new_status in {"ready", "in_progress"} and _require_trace(config):
        traces = (ent.data or {}).get("traces_to") or []
        if not traces:
            raise WorkOrderError(
                "missing_trace",
                f"{wo_id} has no traces_to; cannot move to {new_status}",
            )

    if new_status == "done" and not reason:
        # allow done without reason in v1
        pass
    if current == "done" and new_status == "in_progress" and not reason:
        raise WorkOrderError("reason_required", "Reopening a done WO requires a reason")

    path = safe_resolve(root, ent.path)
    post = load_frontmatter(path)
    old_status = post.get("status")
    post["status"] = new_status
    write_frontmatter(path, post)

    # reindex to refresh entity
    await reindex_project(session, project_id)
    await record_audit(
        session,
        project_id=project_id,
        action="wo.status_change",
        actor=actor,
        entity_key=wo_id,
        data={"from": old_status, "to": new_status, "reason": reason},
    )
    await session.commit()

    view = await get_work_order(session, project_id, wo_id)
    assert view is not None
    return view


def next_wo_id(root: Path) -> str:
    max_n = 0
    wo_root = root / "work-orders"
    if wo_root.is_dir():
        for path in wo_root.rglob("*.md"):
            m = WO_NUM_RE.search(path.stem)
            if m:
                max_n = max(max_n, int(m.group(1)))
            try:
                post = load_frontmatter(path)
                mid = str(post.get("id") or "")
                m2 = WO_NUM_RE.search(mid)
                if m2:
                    max_n = max(max_n, int(m2.group(1)))
            except Exception:
                continue
    return f"WO-{max_n + 1:04d}"


def render_work_order_markdown(
    *,
    wo_id: str,
    title: str,
    status: str = "backlog",
    phase: int = 1,
    order: int = 1,
    assignees: list | None = None,
    traces_to: list | None = None,
    summary: str = "",
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    requirements_md: str = "",
    blueprints: list[str] | None = None,
    implementation_plan: list[str] | None = None,
    e2e_tests_md: str = "",
) -> str:
    assignees = assignees or []
    traces_to = traces_to or []
    in_scope = in_scope or []
    out_of_scope = out_of_scope or []
    blueprints = blueprints or []
    implementation_plan = implementation_plan or []

    def bullets(items: list[str]) -> str:
        if not items:
            return "- _(none)_\n"
        return "".join(f"- {i}\n" for i in items)

    if traces_to:
        traces_block = "traces_to:\n" + "\n".join(f"  - {t}" for t in traces_to)
    else:
        traces_block = "traces_to: []"

    if assignees:
        assignees_block = "assignees:\n" + "\n".join(f"  - {a}" for a in assignees)
    else:
        assignees_block = "assignees: []"

    req_section = requirements_md.strip() or "_Copy REQ/AC blocks from the FRD._"
    bp_section = bullets(blueprints) if blueprints else "- _(link blueprints)_\n"
    plan_section = ""
    if implementation_plan:
        plan_section = "".join(f"{i + 1}. {step}\n" for i, step in enumerate(implementation_plan))
    else:
        plan_section = "1. _TODO_\n"
    e2e = e2e_tests_md.strip() or "### COV_TODO\n\n**@COV_TODO.1 — should …**\n\n1. …\n"

    return f"""---
id: {wo_id}
status: {status}
phase: {phase}
{assignees_block}
{traces_block}
order: {order}
---

# {wo_id}: {title}

## Summary

{summary.strip() or title}

## In Scope

{bullets(in_scope)}
## Out of Scope

{bullets(out_of_scope)}
## Requirements

{req_section}

## Blueprints

{bp_section}
## Implementation Plan

{plan_section}
## E2E Acceptance Tests

{e2e}
"""


def _alloc_wo_id(root: Path, preferred: str | None, used: set[str]) -> str:
    if preferred:
        candidate = preferred.strip()
        if not re.fullmatch(r"WO-\d{1,6}", candidate):
            raise WorkOrderError(
                "invalid_id",
                f"Invalid work order id '{preferred}'. Use format WO-0001.",
            )
        if candidate not in used:
            existing = (
                list((root / "work-orders").rglob(f"{candidate}.md"))
                if (root / "work-orders").exists()
                else []
            )
            if not existing:
                used.add(candidate)
                return candidate
    wo_id = next_wo_id(root)
    while wo_id in used:
        m = WO_NUM_RE.search(wo_id)
        n = int(m.group(1)) + 1 if m else len(used) + 1
        wo_id = f"WO-{n:04d}"
    used.add(wo_id)
    return wo_id


def write_work_orders_batch(
    root: Path,
    work_orders: list[dict],
) -> list[dict[str, str]]:
    """Write a batch of work-order dicts to the vault and return written descriptors."""
    written: list[dict[str, str]] = []
    used: set[str] = set()
    for i, wo in enumerate(work_orders, start=1):
        status = str(wo.get("status") or "backlog")
        if status not in WO_STATUSES:
            raise WorkOrderError("invalid_status", f"Unknown status '{status}'")
        wo_id = _alloc_wo_id(root, wo.get("id"), used)
        phase = int(wo.get("phase") or 1)
        md = render_work_order_markdown(
            wo_id=wo_id,
            title=wo.get("title") or wo_id,
            status=status,
            phase=phase,
            order=int(wo.get("order") or i),
            assignees=list(wo.get("assignees") or []),
            traces_to=list(wo.get("traces_to") or []),
            summary=wo.get("summary") or "",
            in_scope=list(wo.get("in_scope") or []),
            out_of_scope=list(wo.get("out_of_scope") or []),
            implementation_plan=list(wo.get("implementation_plan") or []),
            blueprints=list(wo.get("blueprints") or []),
            requirements_md=wo.get("requirements_md") or "",
            e2e_tests_md=wo.get("e2e_tests_md") or "",
        )
        phase_dir = root / "work-orders" / f"phase-{phase:02d}"
        phase_dir.mkdir(parents=True, exist_ok=True)
        path = phase_dir / f"{wo_id}.md"
        write_text_atomic(path, md)
        written.append({"id": wo_id, "path": str(path.relative_to(root))})
    return written


async def create_work_order(
    session: AsyncSession,
    project_id: str,
    *,
    title: str,
    wo_id: str | None = None,
    status: str = "ready",
    phase: int = 1,
    order: int | None = None,
    assignees: list[str] | None = None,
    traces_to: list[str] | None = None,
    summary: str = "",
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    requirements_md: str = "",
    blueprints: list[str] | None = None,
    implementation_plan: list[str] | None = None,
    e2e_tests_md: str = "",
    actor: str = "system",
) -> WorkOrderView:
    root = project_path(project_id)
    if not root.exists():
        raise WorkOrderError("not_found", f"Project vault not found: {project_id}")
    if status not in WO_STATUSES:
        raise WorkOrderError("invalid_status", f"Unknown status '{status}'")
    if not title or not title.strip():
        raise WorkOrderError("invalid_title", "Work order title is required")

    if order is None:
        existing = await list_work_orders(session, project_id, phase=phase)
        order = max((w.order or 0 for w in existing), default=0) + 1

    written = write_work_orders_batch(
        root,
        [
            {
                "id": wo_id,
                "title": title.strip(),
                "status": status,
                "phase": phase,
                "order": order,
                "assignees": assignees or [],
                "traces_to": traces_to or [],
                "summary": summary,
                "in_scope": in_scope or [],
                "out_of_scope": out_of_scope or [],
                "requirements_md": requirements_md,
                "blueprints": blueprints or [],
                "implementation_plan": implementation_plan or [],
                "e2e_tests_md": e2e_tests_md,
            }
        ],
    )
    created_id = written[0]["id"]
    await reindex_project(session, project_id)
    await record_audit(
        session,
        project_id=project_id,
        action="wo.create",
        actor=actor,
        entity_key=created_id,
        data={"path": written[0]["path"], "status": status, "phase": phase},
    )
    await session.commit()
    view = await get_work_order(session, project_id, created_id)
    assert view is not None
    return view


def _to_view(ent: Entity) -> WorkOrderView:
    data = ent.data or {}
    return WorkOrderView(
        id=ent.external_key,
        title=ent.title,
        status=str(data.get("status") or "backlog"),
        phase=data.get("phase"),
        order=data.get("order"),
        assignees=list(data.get("assignees") or []),
        traces_to=list(data.get("traces_to") or []),
        path=ent.path,
        body_md=ent.body_md,
        data=data,
    )
