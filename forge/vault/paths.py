from __future__ import annotations

import re
from pathlib import Path

from forge.config import Settings, get_settings

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")


def validate_project_id(project_id: str) -> str:
    if not SLUG_RE.match(project_id):
        raise ValueError(
            f"Invalid project id '{project_id}'. "
            "Use lowercase letters, digits, hyphens; start with a letter; max 63 chars."
        )
    return project_id


def project_path(project_id: str, settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    return settings.projects_dir / project_id


def safe_resolve(project_root: Path, relative: str | Path) -> Path:
    """Resolve a path under project_root; raise if escape attempted."""
    root = project_root.resolve()
    target = (root / relative).resolve()
    if not str(target).startswith(str(root)):
        raise ValueError(f"Path escapes project root: {relative}")
    return target
