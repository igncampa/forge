from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

OutputKind = Literal["frd", "files", "work_orders", "feedback", "agent_brief"]


@dataclass(frozen=True)
class CoachMode:
    id: str
    label: str
    description: str
    output_kind: OutputKind
    # Relative path under templates/coach/modes/
    default_prompt_file: str
    # What the user is editing / generating
    context_hint: str


MODES: dict[str, CoachMode] = {
    "requirements": CoachMode(
        id="requirements",
        label="Requirements",
        description="Clarify rough notes and rewrite a full FRD (REQ/AC structure).",
        output_kind="frd",
        default_prompt_file="requirements.system.md",
        context_hint="Uses requirements + overview docs (or pasted notes).",
    ),
    "blueprints": CoachMode(
        id="blueprints",
        label="Blueprints",
        description="Draft or refine foundation/feature blueprints from requirements.",
        output_kind="files",
        default_prompt_file="blueprints.system.md",
        context_hint="Uses requirements (and existing blueprints if present).",
    ),
    "work_orders": CoachMode(
        id="work_orders",
        label="Work orders",
        description="Draft or refine implementable work orders from REQs/blueprints.",
        output_kind="work_orders",
        default_prompt_file="work_orders.system.md",
        context_hint="Uses requirements + blueprints when available.",
    ),
    "feedback": CoachMode(
        id="feedback",
        label="Feedback",
        description="Turn freeform feedback into a structured feedback item (and optional theme).",
        output_kind="feedback",
        default_prompt_file="feedback.system.md",
        context_hint="Paste customer/user feedback; optional project context.",
    ),
    "agent": CoachMode(
        id="agent",
        label="Coding agent brief",
        description="Create a project-specific autonomous agent prompt for draining work orders.",
        output_kind="agent_brief",
        default_prompt_file="agent.system.md",
        context_hint="Uses project id, ready WOs summary, and stack hints from blueprints.",
    ),
}


def get_mode(mode_id: str) -> CoachMode:
    if mode_id not in MODES:
        known = ", ".join(sorted(MODES))
        raise KeyError(f"Unknown coach mode '{mode_id}'. Known: {known}")
    return MODES[mode_id]


def list_modes() -> list[CoachMode]:
    return list(MODES.values())
