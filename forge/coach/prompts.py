from __future__ import annotations

from pathlib import Path

from forge.coach.modes import get_mode
from forge.config import get_settings
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path


class PromptError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _default_prompt_path(mode_id: str) -> Path:
    mode = get_mode(mode_id)
    return get_settings().templates_dir / "coach" / "modes" / mode.default_prompt_file


def _project_prompt_path(project_id: str, mode_id: str) -> Path:
    return (
        project_path(project_id)
        / ".forge-meta"
        / "coach"
        / "prompts"
        / f"{mode_id}.system.md"
    )


def load_system_prompt(project_id: str | None, mode_id: str) -> tuple[str, str]:
    """Return (prompt_text, source) where source is 'project' | 'default'."""
    get_mode(mode_id)  # validate
    if project_id:
        override = _project_prompt_path(project_id, mode_id)
        if override.exists():
            return override.read_text(encoding="utf-8"), "project"
    default = _default_prompt_path(mode_id)
    if not default.exists():
        raise PromptError("missing_default", f"Default prompt missing for mode {mode_id}")
    return default.read_text(encoding="utf-8"), "default"


def save_system_prompt(project_id: str, mode_id: str, text: str) -> Path:
    get_mode(mode_id)
    if not text.strip():
        raise PromptError("empty", "System prompt cannot be empty")
    path = _project_prompt_path(project_id, mode_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, text if text.endswith("\n") else text + "\n")
    return path


def reset_system_prompt(project_id: str, mode_id: str) -> None:
    """Remove project override so default is used again."""
    get_mode(mode_id)
    path = _project_prompt_path(project_id, mode_id)
    if path.exists():
        path.unlink()


def list_prompt_status(project_id: str) -> list[dict]:
    from forge.coach.modes import list_modes

    rows = []
    for mode in list_modes():
        _, source = load_system_prompt(project_id, mode.id)
        rows.append(
            {
                "mode_id": mode.id,
                "label": mode.label,
                "source": source,
                "override_path": str(
                    _project_prompt_path(project_id, mode.id).relative_to(
                        project_path(project_id)
                    )
                )
                if source == "project"
                else None,
            }
        )
    return rows
