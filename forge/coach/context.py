from __future__ import annotations

from pathlib import Path

from forge.vault.io import read_text
from forge.vault.paths import project_path, safe_resolve

# Named vault packs the coach UI/API can select (not mode-specific).
PACK_GLOBS: dict[str, list[str]] = {
    "requirements": ["requirements/**/*.md"],
    "blueprints": ["blueprints/**/*.md"],
    "work_orders": ["work-orders/**/*.md"],
    "overview": ["overview/**/*.md"],
    "foundation": ["blueprints/foundation/**/*.md"],
    "product": [
        "overview/business-problem.md",
        "overview/product-description.md",
        "overview/personas.md",
        "overview/success-metrics.md",
    ],
    "tech": ["overview/technical-requirements.md", "forge.yaml"],
}

PACK_LABELS: dict[str, str] = {
    "auto": "Mode default pack",
    "requirements": "All requirements (FRDs)",
    "blueprints": "All blueprints",
    "work_orders": "All work orders",
    "overview": "All overview docs",
    "foundation": "Foundation blueprints only",
    "product": "Product canvas (overview product docs)",
    "tech": "Technical context (tech requirements + forge.yaml)",
}

# Mode-specific defaults when pack is "auto" / empty.
MODE_DEFAULT_GLOBS: dict[str, list[str]] = {
    "requirements": [
        "requirements/**/*.md",
        "overview/business-problem.md",
        "overview/product-description.md",
        "overview/personas.md",
        "overview/success-metrics.md",
    ],
    "blueprints": [
        "requirements/**/*.md",
        "overview/technical-requirements.md",
        "blueprints/**/*.md",
    ],
    "work_orders": [
        "requirements/**/*.md",
        "blueprints/**/*.md",
        "work-orders/**/*.md",
    ],
    "feedback": [
        "overview/product-description.md",
        "requirements/**/*.md",
    ],
    "agent": [
        "forge.yaml",
        "overview/technical-requirements.md",
        "blueprints/foundation/**/*.md",
        "work-orders/**/*.md",
    ],
}


def list_context_packs() -> list[dict[str, str]]:
    """Packs for UI/API: auto + named vault groups."""
    out = [{"id": "auto", "label": PACK_LABELS["auto"]}]
    for pid, label in PACK_LABELS.items():
        if pid == "auto":
            continue
        out.append({"id": pid, "label": label})
    return out


def resolve_pack_globs(mode_id: str, pack_id: str | None) -> list[str]:
    """Return globs for a pack id; 'auto'/empty uses mode defaults."""
    pid = (pack_id or "auto").strip().lower()
    if pid in ("", "auto", "mode", "default"):
        return list(
            MODE_DEFAULT_GLOBS.get(
                mode_id, ["requirements/**/*.md", "blueprints/**/*.md"]
            )
        )
    if pid in PACK_GLOBS:
        return list(PACK_GLOBS[pid])
    raise KeyError(f"Unknown context pack: {pack_id}")


def parse_context_selector(value: str | None) -> tuple[str | None, str | None]:
    """Parse UI/API selector into (pack_id, source_path).

    Conventions:
      - empty / pack:auto / auto → mode default pack
      - pack:<id> or known pack id → named pack
      - any other non-empty string → single vault file path
    """
    if not value or not str(value).strip():
        return "auto", None
    raw = str(value).strip()
    lower = raw.lower()
    if lower.startswith("pack:"):
        return lower[5:].strip() or "auto", None
    if lower in PACK_GLOBS or lower in ("auto", "mode", "default"):
        return lower, None
    return None, raw


def collect_paths_text(project_id: str, globs: list[str], *, limit_files: int = 40) -> str:
    root = project_path(project_id)
    if not root.exists():
        return ""
    chunks: list[str] = []
    count = 0
    for pattern in globs:
        for p in sorted(root.glob(pattern)):
            if not p.is_file() or p.name == ".gitkeep":
                continue
            if p.suffix.lower() not in {".md", ".yaml", ".yml", ".txt"}:
                continue
            rel = str(p.relative_to(root))
            try:
                body = read_text(p)
            except Exception:
                continue
            if len(body) > 12000:
                body = body[:12000] + "\n…[truncated]…"
            chunks.append(f"<!-- file: {rel} -->\n{body}")
            count += 1
            if count >= limit_files:
                return "\n\n---\n\n".join(chunks)
    return "\n\n---\n\n".join(chunks)


def collect_mode_context(
    project_id: str,
    mode_id: str,
    *,
    source_path: str | None = None,
    source_text: str | None = None,
    context_pack: str | None = None,
) -> tuple[str, str | None]:
    """Build context blob for a coach mode. Returns (text, primary_path).

    Priority:
      1. Non-empty source_text (paste) — overrides everything
      2. context_pack (named pack or auto)
      3. source_path as pack:… selector, named pack id, or single file
      4. Mode default pack (auto)
    """
    if source_text and source_text.strip():
        return source_text.strip(), source_path

    pack_id = context_pack
    file_path = source_path

    # Allow source_path to carry pack:… or a bare pack id (UI single-select).
    if file_path and not pack_id:
        parsed_pack, parsed_path = parse_context_selector(file_path)
        if parsed_pack is not None:
            pack_id = parsed_pack
            file_path = None
        else:
            file_path = parsed_path

    root = project_path(project_id)
    if file_path:
        path = safe_resolve(root, file_path)
        if path.exists() and path.is_file():
            return read_text(path), file_path

    try:
        globs = resolve_pack_globs(mode_id, pack_id)
    except KeyError:
        globs = resolve_pack_globs(mode_id, "auto")

    text = collect_paths_text(project_id, globs)
    if not text.strip():
        label = pack_id or "auto"
        text = (
            f"# Empty context (pack `{label}` for mode `{mode_id}`)\n\n"
            "_No matching vault files yet. Paste notes in the coach UI or create an FRD first._\n"
        )
    # primary_path stays None for multi-file packs; encode pack for session metadata
    primary = f"pack:{pack_id or 'auto'}" if not file_path else file_path
    return text, primary
