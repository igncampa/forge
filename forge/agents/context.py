from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from forge.graph import query as gq


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


async def pack_context(
    session: AsyncSession,
    project_id: str,
    seed_keys: list[str],
    *,
    depth: int = 2,
    token_budget: int = 12_000,
) -> str:
    """Assemble compact markdown context from graph neighborhood of seed keys."""
    collected: dict[str, tuple[int, str, str, str]] = {}
    # key -> (priority, type, title, body)

    priority = {
        "requirement": 10,
        "acceptance_criterion": 9,
        "feature_blueprint": 8,
        "foundation_blueprint": 7,
        "work_order": 6,
        "feature_requirement": 5,
        "artifact": 5,
        "overview_doc": 4,
        "phase": 1,
    }

    for key in seed_keys:
        ent = await gq.get_entity_by_key(session, project_id, key)
        if ent is None:
            continue
        collected[ent.external_key] = (
            priority.get(ent.type, 3),
            ent.type,
            ent.title,
            ent.body_md or "",
        )
        neigh = await gq.neighbors(session, project_id, ent.id, depth=depth)
        for n in neigh:
            e = n.entity
            if e.external_key in collected:
                continue
            collected[e.external_key] = (
                priority.get(e.type, 3),
                e.type,
                e.title,
                e.body_md or "",
            )

    # Always try technical requirements
    tech = await gq.get_entity_by_key(session, project_id, "technical-requirements")
    if tech and tech.external_key not in collected:
        collected[tech.external_key] = (
            priority.get(tech.type, 4),
            tech.type,
            tech.title,
            tech.body_md or "",
        )

    ordered = sorted(collected.items(), key=lambda kv: (-kv[1][0], kv[1][1], kv[0]))
    parts: list[str] = ["# Forge Context Pack", ""]
    used = _approx_tokens("\n".join(parts))

    for key, (_pri, etype, title, body) in ordered:
        body_trim = body.strip()
        if len(body_trim) > 4000:
            body_trim = body_trim[:4000] + "\n\n…[truncated]…"
        section = f"## {etype}: {key} — {title}\n\n{body_trim}\n"
        cost = _approx_tokens(section)
        if used + cost > token_budget:
            parts.append(f"\n_Stopped packing before `{key}` (token budget)._\n")
            break
        parts.append(section)
        used += cost

    parts.append("## Open questions / assumptions\n\n- _(none recorded)_\n")
    return "\n".join(parts)
