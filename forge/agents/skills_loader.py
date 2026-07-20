from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import frontmatter

from forge.config import get_settings


@dataclass
class Skill:
    id: str
    name: str
    version: int
    body: str
    path: Path


def skills_dir() -> Path:
    return get_settings().templates_dir / "skills"


def list_skills() -> list[Skill]:
    root = skills_dir()
    if not root.is_dir():
        return []
    skills: list[Skill] = []
    for path in sorted(root.glob("*.md")):
        skills.append(load_skill(path.stem))
    return skills


def load_skill(skill_id: str) -> Skill:
    path = skills_dir() / f"{skill_id}.md"
    if not path.exists():
        # allow hyphen/underscore aliases
        alt = skills_dir() / f"{skill_id.replace('-', '_')}.md"
        if alt.exists():
            path = alt
        else:
            raise FileNotFoundError(f"Skill not found: {skill_id} ({path})")
    post = frontmatter.loads(path.read_text(encoding="utf-8"))
    sid = str(post.get("id") or path.stem)
    return Skill(
        id=sid,
        name=str(post.get("name") or sid),
        version=int(post.get("version") or 1),
        body=post.content,
        path=path,
    )
