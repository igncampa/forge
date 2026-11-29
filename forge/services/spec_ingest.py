from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from forge.graph.sync import reindex_project
from forge.services.audit import record_audit
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path, safe_resolve, validate_project_id

ALLOWED_SPEC_EXTS = {".md", ".txt", ".yaml", ".yml", ".json"}
SKIP_DIR_NAMES = {
    ".git",
    ".agents",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
}
SKIP_ROOT_FILES = {"AGENTS.md", "GEMINI.md", "CLAUDE.md"}


class IngestError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class IngestSummary:
    project_id: str
    source_path: str
    target_dir: str
    files_copied: list[str] = field(default_factory=list)
    entities_upserted: int = 0


async def ingest_spec(
    session: AsyncSession,
    project_id: str,
    source_path: str | Path,
    *,
    target_dir: str = "artifacts/spec",
    actor: str = "system",
) -> IngestSummary:
    """Import markdown/text specification files from a local file or directory into the vault."""
    validate_project_id(project_id)
    root = project_path(project_id)
    if not root.exists():
        raise IngestError("not_found", f"Project vault not found: {project_id}")

    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise IngestError("not_found", f"Source path not found: {source_path}")

    try:
        dest_base = safe_resolve(root, target_dir)
    except ValueError as e:
        raise IngestError("invalid_target", str(e)) from e

    dest_base.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []

    if src.is_file():
        dest = safe_resolve(root, Path(target_dir) / src.name)
        write_text_atomic(dest, src.read_text(encoding="utf-8", errors="replace"))
        copied.append(str(dest.relative_to(root)))
    else:
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(src)
            if any(part.startswith(".") or part in SKIP_DIR_NAMES for part in rel.parts[:-1]):
                continue
            if path.name.startswith("."):
                continue
            if len(rel.parts) == 1 and path.name in SKIP_ROOT_FILES:
                continue
            if path.suffix.lower() not in ALLOWED_SPEC_EXTS:
                continue
            dest = safe_resolve(root, Path(target_dir) / rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(dest, path.read_text(encoding="utf-8", errors="replace"))
            copied.append(str(dest.relative_to(root)))

    if not copied:
        raise IngestError("empty", f"No markdown or text spec files found in: {source_path}")

    reindex = await reindex_project(session, project_id)
    await record_audit(
        session,
        project_id=project_id,
        action="spec.ingest",
        actor=actor,
        data={"source_path": str(src), "target_dir": target_dir, "files": copied},
    )
    await session.commit()

    return IngestSummary(
        project_id=project_id,
        source_path=str(src),
        target_dir=target_dir,
        files_copied=copied,
        entities_upserted=reindex.entities_upserted,
    )
