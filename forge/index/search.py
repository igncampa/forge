from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import CodeFile, CodeSymbol, Entity


async def hybrid_search(
    session: AsyncSession,
    project_id: str,
    query: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Keyword search across vault entities + code symbols/files."""
    q = query.strip()
    if not q:
        return []
    like = f"%{q}%"
    results: list[dict[str, Any]] = []

    ents = (
        await session.execute(
            select(Entity)
            .where(
                Entity.project_id == project_id,
                or_(
                    Entity.title.ilike(like),
                    Entity.external_key.ilike(like),
                    Entity.body_md.ilike(like),
                ),
            )
            .limit(limit)
        )
    ).scalars().all()
    for e in ents:
        results.append(
            {
                "source": "vault",
                "type": e.type,
                "external_key": e.external_key,
                "title": e.title,
                "path": e.path,
                "snippet": (e.body_md or "")[:400],
            }
        )

    symbols = (
        await session.execute(
            select(CodeSymbol, CodeFile)
            .join(CodeFile, CodeFile.id == CodeSymbol.file_id)
            .where(
                CodeSymbol.project_id == project_id,
                or_(
                    CodeSymbol.name.ilike(like),
                    CodeSymbol.signature.ilike(like),
                ),
            )
            .limit(limit)
        )
    ).all()
    for sym, cf in symbols:
        results.append(
            {
                "source": "code",
                "type": "code_symbol",
                "external_key": sym.name,
                "title": f"{sym.kind} {sym.name}",
                "path": cf.path,
                "snippet": sym.signature or "",
                "line": sym.start_line,
                "language": cf.language,
            }
        )

    files = (
        await session.execute(
            select(CodeFile)
            .where(
                CodeFile.project_id == project_id,
                CodeFile.path.ilike(like),
            )
            .limit(max(2, limit // 2))
        )
    ).scalars().all()
    for cf in files:
        results.append(
            {
                "source": "code",
                "type": "code_file",
                "external_key": cf.path,
                "title": cf.path,
                "path": cf.path,
                "snippet": f"{cf.language or 'file'} · {cf.size} bytes",
            }
        )

    # stable de-dupe by source+path+key
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for r in results:
        k = f"{r.get('source')}:{r.get('path')}:{r.get('external_key')}:{r.get('line')}"
        if k in seen:
            continue
        seen.add(k)
        deduped.append(r)
        if len(deduped) >= limit:
            break
    return deduped
