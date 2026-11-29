from __future__ import annotations

import re
import shutil
from pathlib import Path

from forge.config import Settings, get_settings
from forge.vault.paths import project_path, safe_resolve, validate_project_id
from forge.vault.templates import init_project

SAFE_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")

# Paths relative to a project vault that can be promoted as reusable org templates
PROMOTABLE_GLOBS = [
    "blueprints/foundation/**/*.md",
    "blueprints/features/**/*.md",
    "overview/*.md",
    "requirements/**/*.md",
]


class TemplateError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def list_org_templates(settings: Settings | None = None) -> list[dict]:
    settings = settings or get_settings()
    root = settings.org_templates_dir
    if not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        files = [str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()]
        out.append({"id": d.name, "path": str(d), "files": len(files)})
    return out


def promote_path(
    project_id: str,
    relative_path: str,
    *,
    template_id: str,
    settings: Settings | None = None,
) -> Path:
    """Copy a vault file or directory into org templates under template_id."""
    settings = settings or get_settings()
    validate_project_id(project_id)
    if not SAFE_NAME.match(template_id):
        raise TemplateError(
            "invalid_id",
            "template_id must be lowercase slug (letters, digits, _-)",
        )
    src_root = project_path(project_id, settings)
    try:
        src = safe_resolve(src_root, relative_path)
    except ValueError as e:
        raise TemplateError("invalid_path", "Path escapes project vault") from e
    if not src.exists():
        raise TemplateError("not_found", f"Source not found: {relative_path}")

    dest_root = settings.org_templates_dir / template_id
    dest_root.mkdir(parents=True, exist_ok=True)
    rel = Path(relative_path)
    dest = dest_root / rel
    if src.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    manifest = dest_root / "manifest.yaml"
    if not manifest.exists():
        manifest.write_text(
            f"id: {template_id}\nsource_project: {project_id}\n",
            encoding="utf-8",
        )
    return dest


def promote_foundations(
    project_id: str,
    *,
    template_id: str,
    settings: Settings | None = None,
) -> list[str]:
    """Promote foundation blueprints + technical requirements as a pack."""
    settings = settings or get_settings()
    root = project_path(project_id, settings)
    written: list[str] = []
    candidates = [
        "blueprints/foundation",
        "overview/technical-requirements.md",
    ]
    for rel in candidates:
        src = root / rel
        if src.exists():
            promote_path(project_id, rel, template_id=template_id, settings=settings)
            written.append(rel)
    if not written:
        raise TemplateError("empty", "No foundation files found to promote")
    return written


def init_from_template(
    project_id: str,
    template_id: str,
    *,
    name: str | None = None,
    force: bool = False,
    settings: Settings | None = None,
) -> Path:
    """Create a project from default scaffold, then overlay org template files."""
    settings = settings or get_settings()
    if not SAFE_NAME.match(template_id):
        raise TemplateError("invalid_id", f"Unknown/invalid template: {template_id}")
    tpl = settings.org_templates_dir / template_id
    if not tpl.is_dir():
        raise TemplateError("not_found", f"Template not found: {template_id}")

    root = init_project(project_id, name=name, with_sample=False, force=force, settings=settings)
    # overlay template files (skip manifest)
    for path in tpl.rglob("*"):
        if not path.is_file():
            continue
        if path.name == "manifest.yaml":
            continue
        rel = path.relative_to(tpl)
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    return root
