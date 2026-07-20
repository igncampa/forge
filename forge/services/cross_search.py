from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import Entity

# Entity types that compound well across projects
CROSS_TYPES = {
    "foundation_blueprint",
    "feature_blueprint",
    "overview_doc",
    "requirement",
}


async def cross_project_search(
    session: AsyncSession,
    query: str,
    *,
    limit: int = 30,
    types: list[str] | None = None,
) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        return []
    like = f"%{q}%"
    type_filter = types or sorted(CROSS_TYPES)
    rows = (
        await session.execute(
            select(Entity)
            .where(
                Entity.type.in_(type_filter),
                or_(
                    Entity.title.ilike(like),
                    Entity.external_key.ilike(like),
                    Entity.body_md.ilike(like),
                ),
            )
            .order_by(Entity.project_id, Entity.type, Entity.external_key)
            .limit(limit)
        )
    ).scalars().all()

    # Prefer ADR hits: surface snippets containing ADR-
    results: list[dict[str, Any]] = []
    for e in rows:
        snippet = e.body_md or ""
        # boost ADR sections in snippet
        idx = snippet.lower().find("adr-")
        if idx >= 0:
            start = max(0, idx - 40)
            snippet = snippet[start : start + 300]
        else:
            snippet = snippet[:300]
        results.append(
            {
                "project_id": e.project_id,
                "type": e.type,
                "external_key": e.external_key,
                "title": e.title,
                "path": e.path,
                "snippet": snippet,
            }
        )
    return results
