from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    ".next",
    "coverage",
    ".forge",
}

SKIP_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".mp3",
    ".so",
    ".dylib",
    ".dll",
    ".pyc",
    ".pyo",
    ".class",
    ".o",
    ".a",
}

LANG_BY_EXT = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".cpp": "cpp",
    ".c": "c",
    ".h": "c",
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
}

PYTHON_RE = [
    (re.compile(r"^class\s+([A-Za-z_][A-Za-z0-9_]*)"), "class"),
    (re.compile(r"^(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)"), "function"),
]
TS_RE = [
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_][A-Za-z0-9_]*)"), "class"),
    (
        re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)"),
        "function",
    ),
    (
        re.compile(
            r"^\s*(?:export\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?\("
        ),
        "function",
    ),
    (re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_][A-Za-z0-9_]*)"), "interface"),
    (re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_][A-Za-z0-9_]*)\s*="), "type"),
]
GO_RE = [
    (re.compile(r"^func\s+(?:\([^)]+\)\s+)?([A-Za-z_][A-Za-z0-9_]*)"), "function"),
    (re.compile(r"^type\s+([A-Za-z_][A-Za-z0-9_]*)\s+struct"), "struct"),
    (re.compile(r"^type\s+([A-Za-z_][A-Za-z0-9_]*)\s+interface"), "interface"),
]


@dataclass
class ExtractedSymbol:
    name: str
    kind: str
    start_line: int
    end_line: int
    signature: str


def language_for(path: Path) -> str | None:
    return LANG_BY_EXT.get(path.suffix.lower())


def should_skip_dir(name: str) -> bool:
    return name in SKIP_DIRS


def should_skip_file(path: Path) -> bool:
    if path.suffix.lower() in SKIP_EXTS:
        return True
    return False


def extract_symbols(path: Path, text: str, language: str | None) -> list[ExtractedSymbol]:
    if language == "python":
        patterns = PYTHON_RE
    elif language in {"typescript", "javascript"}:
        patterns = TS_RE
    elif language == "go":
        patterns = GO_RE
    else:
        return []

    lines = text.splitlines()
    found: list[ExtractedSymbol] = []
    for i, line in enumerate(lines, start=1):
        for cre, kind in patterns:
            m = cre.match(line)
            if m:
                found.append(
                    ExtractedSymbol(
                        name=m.group(1),
                        kind=kind,
                        start_line=i,
                        end_line=i,
                        signature=line.strip()[:200],
                    )
                )
                break
    return found


def iter_source_files(root: Path, *, max_file_bytes: int = 200_000) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not should_skip_dir(d)]
        for name in filenames:
            path = Path(dirpath) / name
            if should_skip_file(path):
                continue
            try:
                if path.stat().st_size > max_file_bytes:
                    continue
            except OSError:
                continue
            files.append(path)
    return files
