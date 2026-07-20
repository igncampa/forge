from __future__ import annotations

import os
import tempfile
from pathlib import Path

import frontmatter


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_frontmatter(path: Path) -> frontmatter.Post:
    text = read_text(path)
    return frontmatter.loads(text)


def dump_frontmatter(post: frontmatter.Post) -> str:
    return frontmatter.dumps(post) + "\n"


def write_frontmatter(path: Path, post: frontmatter.Post) -> None:
    write_text_atomic(path, dump_frontmatter(post))
