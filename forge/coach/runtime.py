from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from forge.coach.apply import ApplyError, apply_draft_payload
from forge.coach.context import collect_mode_context
from forge.coach.llm import CoachLLMError, llm_json
from forge.coach.modes import get_mode, list_modes
from forge.coach.prompts import PromptError, load_system_prompt
from forge.coach.session import (
    CoachSession,
    load_session,
    list_sessions,
    new_session_id,
    save_session,
)

MAX_QUESTION_ROUNDS = 2
MAX_QUESTIONS_PER_ROUND = 5


class CoachError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _apply_model_turn(session: CoachSession, raw: dict) -> None:
    action = (raw.get("action") or "").lower()
    mode = get_mode(session.mode_id)

    if action == "ask":
        questions = [str(q).strip() for q in (raw.get("questions") or []) if str(q).strip()]
        questions = questions[:MAX_QUESTIONS_PER_ROUND]
        if questions:
            session.question_round += 1
            session.pending_questions = questions
            session.phase = "collecting"
            q_text = "I have a few clarifying questions:\n\n" + "\n".join(
                f"{i + 1}. {q}" for i, q in enumerate(questions)
            )
            q_text += (
                "\n\nReply with answers (numbered is fine), or say **skip** to produce a draft now."
            )
            session.messages.append({"role": "assistant", "content": q_text, "at": _now()})
            return
        if not _has_ready_payload(raw, mode.output_kind):
            raise CoachError("llm_parse", "Model returned ask with no questions")
        action = "ready"

    if action in {"ready", "draft", "generate"} or _has_ready_payload(raw, mode.output_kind):
        draft = _normalize_draft(raw, mode.output_kind)
        session.draft = draft
        session.phase = "draft_ready"
        session.pending_questions = []
        summary = _draft_summary(draft, mode.output_kind)
        session.messages.append(
            {
                "role": "assistant",
                "content": (
                    f"Draft ready for **{mode.label}**.\n\n{summary}\n\n"
                    "Review below, edit if the UI allows, then **Apply to vault**."
                ),
                "at": _now(),
            }
        )
        return

    raise CoachError("llm_parse", f"Unknown model action/payload: {action or list(raw.keys())}")


def _has_ready_payload(raw: dict, kind: str) -> bool:
    if kind == "frd":
        return bool(raw.get("frd_markdown") or raw.get("markdown"))
    if kind == "files":
        return bool(raw.get("files") or raw.get("blueprints"))
    if kind == "work_orders":
        return bool(raw.get("work_orders"))
    if kind == "feedback":
        return bool(raw.get("feedback") or raw.get("content"))
    if kind == "agent_brief":
        return bool(raw.get("content") or raw.get("agent_prompt"))
    return False


def _normalize_draft(raw: dict, kind: str) -> dict[str, Any]:
    if kind == "frd":
        return {
            "kind": "frd",
            "frd_markdown": raw.get("frd_markdown") or raw.get("markdown") or "",
            "suggested_path": raw.get("suggested_path") or raw.get("path"),
        }
    if kind == "files":
        files = raw.get("files") or raw.get("blueprints") or []
        return {"kind": "files", "files": files, "blueprints": files}
    if kind == "work_orders":
        return {
            "kind": "work_orders",
            "work_orders": raw.get("work_orders") or [],
            "blueprints": raw.get("blueprints") or [],
        }
    if kind == "feedback":
        fb = raw.get("feedback") or {
            "content": raw.get("content"),
            "end_user_email": raw.get("end_user_email") or raw.get("email"),
            "title": raw.get("title"),
        }
        return {"kind": "feedback", "feedback": fb, "theme": raw.get("theme")}
    if kind == "agent_brief":
        return {
            "kind": "agent_brief",
            "path": raw.get("path") or ".forge-meta/agent-prompt.md",
            "content": raw.get("content") or raw.get("agent_prompt") or "",
        }
    return {"kind": kind, **raw}


def _draft_summary(draft: dict, kind: str) -> str:
    if kind == "frd":
        path = draft.get("suggested_path") or "requirements/.../FRD.md"
        lines = len((draft.get("frd_markdown") or "").splitlines())
        return f"Suggested path: `{path}` ({lines} lines)"
    if kind == "files":
        files = draft.get("files") or []
        paths = ", ".join(f.get("path", "?") for f in files[:8])
        return f"{len(files)} file(s): {paths}"
    if kind == "work_orders":
        wos = draft.get("work_orders") or []
        titles = ", ".join((w.get("title") or w.get("id") or "?")[:40] for w in wos[:6])
        return f"{len(wos)} work order(s): {titles}"
    if kind == "feedback":
        fb = draft.get("feedback") or {}
        return f"Feedback draft ({len(str(fb.get('content') or ''))} chars)"
    if kind == "agent_brief":
        return f"Agent brief → `{draft.get('path')}`"
    return "Draft payload ready."


async def start_session(
    project_id: str,
    mode_id: str,
    *,
    source_path: str | None = None,
    source_text: str | None = None,
    context_pack: str | None = None,
    system_prompt_override: str | None = None,
    skip_questions: bool = False,
    fixture: dict | None = None,
) -> CoachSession:
    try:
        mode = get_mode(mode_id)
    except KeyError as e:
        raise CoachError("unknown_mode", str(e)) from e

    if system_prompt_override and system_prompt_override.strip():
        system_prompt = system_prompt_override.strip()
        prompt_source = "session"
    else:
        try:
            system_prompt, prompt_source = load_system_prompt(project_id, mode_id)
        except PromptError as e:
            raise CoachError(e.code, e.message) from e

    text, path = collect_mode_context(
        project_id,
        mode_id,
        source_path=source_path,
        source_text=source_text,
        context_pack=context_pack,
    )

    user_lead = (
        f"Mode: {mode.id} ({mode.label}).\n"
        + (
            "Produce the final draft now without asking questions.\n"
            if skip_questions
            else "Ask clarifying questions only if needed; otherwise produce the draft.\n"
        )
        + "Respond with ONLY valid JSON per the system contract.\n\n"
        + f"# Context\n\n{text}"
    )

    session = CoachSession(
        id=new_session_id(),
        project_id=project_id,
        mode_id=mode_id,
        source_path=path,
        source_text=text,
        system_prompt=system_prompt,
        system_prompt_source=prompt_source,
        messages=[
            {"role": "system", "content": system_prompt, "at": _now()},
            {"role": "user", "content": user_lead, "at": _now()},
        ],
    )

    try:
        raw = await llm_json(
            [{"role": m["role"], "content": m["content"]} for m in session.messages],
            fixture=fixture,
        )
    except CoachLLMError as e:
        raise CoachError(e.code, e.message) from e

    _apply_model_turn(session, raw)
    save_session(session)
    return session


async def reply_session(
    project_id: str,
    session_id: str,
    user_message: str,
    *,
    fixture: dict | None = None,
) -> CoachSession:
    try:
        session = load_session(project_id, session_id)
    except FileNotFoundError as e:
        raise CoachError("not_found", f"Session not found: {session_id}") from e

    if session.phase == "applied":
        raise CoachError("finished", "Session already applied; start a new one.")

    msg = user_message.strip()
    session.messages.append({"role": "user", "content": msg, "at": _now()})

    messages = [{"role": m["role"], "content": m["content"]} for m in session.messages]
    if session.question_round >= MAX_QUESTION_ROUNDS or msg.lower() in {
        "skip",
        "skip questions",
        "draft",
        "just draft",
        "ready",
        "generate",
    }:
        messages.append(
            {
                "role": "user",
                "content": "Please respond with action=ready (or draft) now using best effort.",
            }
        )

    try:
        raw = await llm_json(messages, fixture=fixture)
    except CoachLLMError as e:
        raise CoachError(e.code, e.message) from e

    _apply_model_turn(session, raw)
    save_session(session)
    return session


async def apply_session(
    session_db: AsyncSession,
    project_id: str,
    session_id: str,
    *,
    overrides: dict[str, Any] | None = None,
    actor: str = "ui",
) -> dict[str, Any]:
    try:
        session = load_session(project_id, session_id)
    except FileNotFoundError as e:
        raise CoachError("not_found", f"Session not found: {session_id}") from e
    if not session.draft:
        raise CoachError("no_draft", "No draft to apply")
    try:
        result = await apply_draft_payload(
            session_db,
            project_id,
            session.mode_id,
            session.draft,
            overrides=overrides,
            actor=actor,
        )
    except ApplyError as e:
        raise CoachError(e.code, e.message) from e
    session.phase = "applied"
    save_session(session)
    return {"session_id": session_id, "mode_id": session.mode_id, **result}


def public_view(session: CoachSession, *, include_draft: bool = True) -> dict[str, Any]:
    visible = []
    for m in session.messages:
        if m.get("role") not in {"user", "assistant"}:
            continue
        content = m.get("content") or ""
        if m.get("role") == "user" and len(content) > 900 and "# Context" in content:
            content = content[:350] + "\n\n…[context omitted in chat view]…"
        visible.append({"role": m["role"], "content": content, "at": m.get("at")})
    mode = get_mode(session.mode_id)
    return {
        "id": session.id,
        "project_id": session.project_id,
        "mode_id": session.mode_id,
        "mode_label": mode.label,
        "phase": session.phase,
        "source_path": session.source_path,
        "question_round": session.question_round,
        "pending_questions": session.pending_questions,
        "system_prompt": session.system_prompt,
        "system_prompt_source": session.system_prompt_source,
        "draft": session.draft if include_draft else None,
        "messages": visible,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def modes_public() -> list[dict[str, Any]]:
    return [
        {
            "id": m.id,
            "label": m.label,
            "description": m.description,
            "output_kind": m.output_kind,
            "context_hint": m.context_hint,
        }
        for m in list_modes()
    ]
