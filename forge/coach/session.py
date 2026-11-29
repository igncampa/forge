from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path

Phase = Literal["collecting", "draft_ready", "applied"]


@dataclass
class CoachSession:
    id: str
    project_id: str
    mode_id: str
    source_path: str | None
    source_text: str
    system_prompt: str
    system_prompt_source: str  # default | project | session
    messages: list[dict] = field(default_factory=list)
    phase: Phase = "collecting"
    question_round: int = 0
    pending_questions: list[str] = field(default_factory=list)
    # Generic draft payload from last model "ready" turn
    draft: dict[str, Any] | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> CoachSession:
        allowed = set(cls.__dataclass_fields__)
        # backwards compat: draft_markdown -> draft.frd
        if "draft" not in data and data.get("draft_markdown"):
            data = {
                **data,
                "draft": {
                    "kind": "frd",
                    "frd_markdown": data.get("draft_markdown"),
                    "suggested_path": data.get("draft_path"),
                },
                "mode_id": data.get("mode_id") or "requirements",
                "system_prompt": data.get("system_prompt") or "",
                "system_prompt_source": data.get("system_prompt_source") or "default",
            }
        return cls(**{k: v for k, v in data.items() if k in allowed})


def _sessions_dir(project_id: str) -> Path:
    d = project_path(project_id) / ".forge-meta" / "coach" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def session_path(project_id: str, session_id: str) -> Path:
    return _sessions_dir(project_id) / f"{session_id}.json"


def save_session(session: CoachSession) -> None:
    session.updated_at = datetime.now(timezone.utc).isoformat()
    path = session_path(session.project_id, session.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(session.to_dict(), indent=2) + "\n")


def load_session(project_id: str, session_id: str) -> CoachSession:
    path = session_path(project_id, session_id)
    # migrate old path
    legacy = (
        project_path(project_id) / ".forge-meta" / "coach_sessions" / f"{session_id}.json"
    )
    if not path.exists() and legacy.exists():
        data = json.loads(legacy.read_text(encoding="utf-8"))
        sess = CoachSession.from_dict(data)
        save_session(sess)
        return sess
    if not path.exists():
        raise FileNotFoundError(session_id)
    return CoachSession.from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_sessions(project_id: str) -> list[dict]:
    out = []
    for p in sorted(_sessions_dir(project_id).glob("*.json"), reverse=True):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out.append(
                {
                    "id": data.get("id"),
                    "mode_id": data.get("mode_id") or "requirements",
                    "phase": data.get("phase"),
                    "source_path": data.get("source_path"),
                    "updated_at": data.get("updated_at"),
                    "has_draft": bool(data.get("draft") or data.get("draft_markdown")),
                }
            )
        except Exception:
            continue
    # also list legacy
    legacy_dir = project_path(project_id) / ".forge-meta" / "coach_sessions"
    if legacy_dir.is_dir():
        for p in sorted(legacy_dir.glob("*.json"), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                sid = data.get("id")
                if any(x["id"] == sid for x in out):
                    continue
                out.append(
                    {
                        "id": sid,
                        "mode_id": data.get("mode_id") or "requirements",
                        "phase": data.get("phase"),
                        "source_path": data.get("source_path"),
                        "updated_at": data.get("updated_at"),
                        "has_draft": bool(data.get("draft_markdown")),
                    }
                )
            except Exception:
                continue
    return out[:50]


def new_session_id() -> str:
    return str(uuid.uuid4())
