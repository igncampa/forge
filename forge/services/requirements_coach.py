"""Compatibility + one-shot generators.

Interactive multi-mode coach lives in `forge.coach`.
This module keeps generate_plan / generate_blueprints and thin wrappers
used by older tests/CLI/API.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.coach.context import collect_mode_context
from forge.coach.llm import CoachLLMError, llm_json
from forge.coach.runtime import (
    CoachError,
    apply_session,
    public_view,
    reply_session,
    start_session,
)
from forge.coach.session import load_session as _load_session
from forge.graph.sync import reindex_project
from forge.services.audit import record_audit
from forge.services.work_orders import next_wo_id, render_work_order_markdown
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path, safe_resolve

# re-export
__all__ = [
    "CoachError",
    "CoachSession",
    "apply_draft",
    "collect_requirements_text",
    "generate_blueprints",
    "generate_plan",
    "list_sessions",
    "load_session",
    "public_session_view",
    "reply_coach",
    "start_coach",
]


class CoachSession:
    """Shim so older code can read .draft_markdown / .draft_path."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    @property
    def draft_markdown(self) -> str | None:
        d = self._inner.draft or {}
        return d.get("frd_markdown")

    @property
    def draft_path(self) -> str | None:
        d = self._inner.draft or {}
        return d.get("suggested_path")


def collect_requirements_text(
    project_id: str, source_path: str | None = None
) -> tuple[str, str | None]:
    return collect_mode_context(
        project_id, "requirements", source_path=source_path, source_text=None
    )


def load_session(project_id: str, session_id: str) -> CoachSession:
    try:
        return CoachSession(_load_session(project_id, session_id))
    except FileNotFoundError as e:
        raise CoachError("not_found", f"Coach session not found: {session_id}") from e


def list_sessions(project_id: str) -> list[dict]:
    from forge.coach.session import list_sessions as _list

    return _list(project_id)


def public_session_view(session: Any, *, include_draft: bool = True) -> dict[str, Any]:
    inner = session._inner if isinstance(session, CoachSession) else session
    view = public_view(inner, include_draft=include_draft)
    draft = view.get("draft") or {}
    if draft.get("kind") == "frd" or draft.get("frd_markdown"):
        view["draft_markdown"] = draft.get("frd_markdown")
        view["draft_path"] = draft.get("suggested_path")
    return view


async def start_coach(
    project_id: str,
    *,
    source_path: str | None = None,
    source_text: str | None = None,
    skip_questions: bool = False,
    fixture: dict | None = None,
    system_prompt_override: str | None = None,
) -> CoachSession:
    # Map old fixture action=draft -> ready
    if fixture and fixture.get("action") == "draft":
        fixture = {**fixture, "action": "ready"}
    s = await start_session(
        project_id,
        "requirements",
        source_path=source_path,
        source_text=source_text,
        system_prompt_override=system_prompt_override,
        skip_questions=skip_questions,
        fixture=fixture,
    )
    return CoachSession(s)


async def reply_coach(
    project_id: str,
    session_id: str,
    user_message: str,
    *,
    fixture: dict | None = None,
) -> CoachSession:
    if fixture and fixture.get("action") == "draft":
        fixture = {**fixture, "action": "ready"}
    s = await reply_session(project_id, session_id, user_message, fixture=fixture)
    return CoachSession(s)


async def apply_draft(
    session_db: AsyncSession,
    project_id: str,
    session_id: str,
    *,
    path: str | None = None,
    markdown: str | None = None,
    actor: str = "ui",
) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if path:
        overrides["suggested_path"] = path
        overrides["path"] = path
    if markdown is not None:
        overrides["frd_markdown"] = markdown
    result = await apply_session(
        session_db, project_id, session_id, overrides=overrides or None, actor=actor
    )
    return {"path": result.get("path"), "session_id": session_id, **result}


GENERATE_SYSTEM = """You are Forge Plan Generator. From finalized requirements markdown, produce work orders and optionally light blueprints.

Rules:
1. Work orders should be implementable in roughly one coding session each.
2. Every work order must traces_to REQ-* ids (or FRD id) from the source — do not invent REQs.
3. Clear Summary, In Scope, Out of Scope, Implementation Plan.
4. Respond ONLY with valid JSON:
{
  "work_orders": [ { "id": null, "title": "...", "status": "backlog", "phase": 1, "order": 1,
    "traces_to": ["REQ-..."], "summary": "...", "in_scope": [], "out_of_scope": [],
    "implementation_plan": [], "blueprints": [], "requirements_md": "" } ],
  "blueprints": [ {"path": "blueprints/features/x.md", "content": "..."} ]
}
If blueprints not requested, return "blueprints": [].
Prefer 3-8 work orders (1-3 if tiny).
"""

BLUEPRINT_SYSTEM = """You are Forge Blueprint Drafter. From finalized requirements, produce light technical blueprints.

Respond ONLY with valid JSON:
{"blueprints":[{"path":"blueprints/foundation/foundation.md","content":"..."},{"path":"blueprints/features/x.md","content":"..."}]}
"""


async def generate_plan(
    session_db: AsyncSession,
    project_id: str,
    *,
    source_path: str | None = None,
    source_text: str | None = None,
    include_blueprints: bool = False,
    apply: bool = False,
    fixture: dict | None = None,
    actor: str = "ui",
) -> dict[str, Any]:
    if source_text and source_text.strip():
        text = source_text.strip()
    else:
        text, _ = collect_requirements_text(project_id, source_path)
    if not text.strip():
        raise CoachError("empty", "No requirements text to generate from")

    user = (
        f"Project: {project_id}\n"
        f"Include blueprints: {include_blueprints}\n\n"
        f"# Requirements\n\n{text}"
    )
    try:
        raw = await llm_json(
            [
                {"role": "system", "content": GENERATE_SYSTEM},
                {"role": "user", "content": user},
            ],
            fixture=fixture,
        )
    except CoachLLMError as e:
        raise CoachError(e.code, e.message) from e

    wos = raw.get("work_orders") or []
    bps = (raw.get("blueprints") or []) if include_blueprints else []
    if not isinstance(wos, list) or not wos:
        raise CoachError("llm_parse", "Model returned no work_orders")

    result: dict[str, Any] = {"work_orders": wos, "blueprints": bps, "applied": None}
    if apply:
        result["applied"] = await _apply_plan(session_db, project_id, wos, bps, actor=actor)
    return result


async def generate_blueprints(
    session_db: AsyncSession,
    project_id: str,
    *,
    source_path: str | None = None,
    source_text: str | None = None,
    apply: bool = False,
    fixture: dict | None = None,
    actor: str = "ui",
) -> dict[str, Any]:
    if source_text and source_text.strip():
        text = source_text.strip()
    else:
        text, _ = collect_requirements_text(project_id, source_path)
    if not text.strip():
        raise CoachError("empty", "No requirements text to generate blueprints from")

    try:
        raw = await llm_json(
            [
                {"role": "system", "content": BLUEPRINT_SYSTEM},
                {
                    "role": "user",
                    "content": f"Project: {project_id}\n\n# Requirements\n\n{text}",
                },
            ],
            fixture=fixture,
        )
    except CoachLLMError as e:
        raise CoachError(e.code, e.message) from e

    bps = raw.get("blueprints") or []
    if not isinstance(bps, list) or not bps:
        raise CoachError("llm_parse", "Model returned no blueprints")

    result: dict[str, Any] = {"blueprints": bps, "applied": None}
    if apply:
        written = await _apply_blueprints_only(session_db, project_id, bps, actor=actor)
        result["applied"] = {"blueprints_written": written}
    return result


async def _apply_blueprints_only(
    session_db: AsyncSession,
    project_id: str,
    blueprints: list[dict],
    *,
    actor: str,
) -> list[str]:
    root = project_path(project_id)
    written: list[str] = []
    for bp in blueprints:
        rel = bp.get("path") or "blueprints/features/generated.md"
        content = bp.get("content") or ""
        if not str(content).strip():
            continue
        dest = safe_resolve(root, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(
            dest, content if str(content).endswith("\n") else str(content) + "\n"
        )
        written.append(rel)
    if not written:
        raise CoachError("empty", "No blueprint content to write")
    await reindex_project(session_db, project_id)
    await record_audit(
        session_db,
        project_id=project_id,
        action="coach.generate_blueprints",
        actor=actor,
        data={"blueprints": written},
    )
    await session_db.commit()
    return written


async def _apply_plan(
    session_db: AsyncSession,
    project_id: str,
    wos: list[dict],
    blueprints: list[dict],
    *,
    actor: str,
) -> dict[str, Any]:
    root = project_path(project_id)
    written_wos: list[dict] = []
    written_bps: list[str] = []
    used_ids: set[str] = set()

    def _alloc_id(preferred: str | None) -> str:
        if preferred and preferred not in used_ids:
            existing = (
                list((root / "work-orders").rglob(f"{preferred}.md"))
                if (root / "work-orders").exists()
                else []
            )
            if not existing:
                used_ids.add(preferred)
                return preferred
        wo_id = next_wo_id(root)
        while wo_id in used_ids:
            m = re.search(r"WO-(\d+)", wo_id)
            n = int(m.group(1)) + 1 if m else len(used_ids) + 1
            wo_id = f"WO-{n:04d}"
        used_ids.add(wo_id)
        return wo_id

    for i, wo in enumerate(wos, start=1):
        wo_id = _alloc_id(wo.get("id"))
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
        written_wos.append({"id": wo_id, "path": str(path.relative_to(root))})

    for bp in blueprints:
        rel = bp.get("path") or "blueprints/features/generated.md"
        content = bp.get("content") or ""
        if not str(content).strip():
            continue
        dest = safe_resolve(root, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(
            dest, content if str(content).endswith("\n") else str(content) + "\n"
        )
        written_bps.append(rel)

    await reindex_project(session_db, project_id)
    await record_audit(
        session_db,
        project_id=project_id,
        action="coach.generate_plan",
        actor=actor,
        data={"work_orders": written_wos, "blueprints": written_bps},
    )
    await session_db.commit()
    return {"work_orders_written": written_wos, "blueprints_written": written_bps}
