from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import Alert, Edge, Entity, Project
from forge.services.audit import record_audit


@dataclass
class Neighbor:
    edge_type: str
    direction: str  # out | in
    entity: Entity


async def get_project(session: AsyncSession, project_id: str) -> Project | None:
    return (
        await session.execute(select(Project).where(Project.id == project_id))
    ).scalar_one_or_none()


async def list_projects(session: AsyncSession) -> list[Project]:
    return list((await session.execute(select(Project).order_by(Project.id))).scalars().all())


async def get_entity_by_key(
    session: AsyncSession, project_id: str, external_key: str, type: str | None = None
) -> Entity | None:
    stmt = select(Entity).where(
        Entity.project_id == project_id, Entity.external_key == external_key
    )
    if type:
        stmt = stmt.where(Entity.type == type)
    rows = (await session.execute(stmt)).scalars().all()
    if not rows:
        return None
    return rows[0]


async def list_entities(
    session: AsyncSession,
    project_id: str,
    *,
    type: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> list[Entity]:
    stmt = select(Entity).where(Entity.project_id == project_id)
    if type:
        stmt = stmt.where(Entity.type == type)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Entity.title.ilike(like), Entity.external_key.ilike(like)))
    stmt = stmt.order_by(Entity.type, Entity.external_key).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def entity_counts(session: AsyncSession, project_id: str) -> dict[str, int]:
    entities = await list_entities(session, project_id, limit=10_000)
    counts: dict[str, int] = {}
    for e in entities:
        counts[e.type] = counts.get(e.type, 0) + 1
    return counts


async def neighbors(
    session: AsyncSession,
    project_id: str,
    entity_id: uuid.UUID,
    *,
    depth: int = 1,
) -> list[Neighbor]:
    """BFS neighbors up to depth (returns flat list of first-hop if depth=1)."""
    if depth < 1:
        return []
    frontier = {entity_id}
    visited = {entity_id}
    result: list[Neighbor] = []
    for _ in range(depth):
        if not frontier:
            break
        edges = (
            await session.execute(
                select(Edge).where(
                    Edge.project_id == project_id,
                    or_(Edge.src_id.in_(frontier), Edge.dst_id.in_(frontier)),
                )
            )
        ).scalars().all()
        next_frontier: set[uuid.UUID] = set()
        other_ids = {
            edge.dst_id if edge.src_id in frontier else edge.src_id for edge in edges
        }
        entities_by_id: dict[uuid.UUID, Entity] = {}
        if other_ids:
            ents = (
                await session.execute(select(Entity).where(Entity.id.in_(other_ids)))
            ).scalars().all()
            entities_by_id = {e.id: e for e in ents}

        for edge in edges:
            if edge.src_id in frontier:
                other_id = edge.dst_id
                direction = "out"
            else:
                other_id = edge.src_id
                direction = "in"
            ent = entities_by_id.get(other_id)
            if ent is None:
                continue
            if other_id not in visited:
                result.append(Neighbor(edge_type=edge.type, direction=direction, entity=ent))
                visited.add(other_id)
                next_frontier.add(other_id)
            elif depth == 1:
                result.append(Neighbor(edge_type=edge.type, direction=direction, entity=ent))
        frontier = next_frontier
    return result


async def list_alerts(
    session: AsyncSession, project_id: str, *, status: str = "open"
) -> list[Alert]:
    stmt = select(Alert).where(Alert.project_id == project_id)
    if status:
        stmt = stmt.where(Alert.status == status)
    stmt = stmt.order_by(Alert.created_at.desc())
    return list((await session.execute(stmt)).scalars().all())


async def resolve_alert(
    session: AsyncSession,
    project_id: str,
    alert_id: uuid.UUID,
    *,
    actor: str = "system",
    note: str | None = None,
) -> Alert | None:
    alert = (
        await session.execute(
            select(Alert).where(Alert.project_id == project_id, Alert.id == alert_id)
        )
    ).scalar_one_or_none()
    if alert is None:
        return None
    alert.status = "resolved"
    alert.resolved_at = datetime.now(timezone.utc)
    if note:
        data = dict(alert.data or {})
        data["resolve_note"] = note
        alert.data = data
    await record_audit(
        session,
        project_id=project_id,
        action="alert.resolve",
        actor=actor,
        data={"alert_id": str(alert_id), **({"note": note} if note else {})},
    )
    await session.commit()
    return alert


async def orphan_work_orders(session: AsyncSession, project_id: str) -> list[Entity]:
    wos = await list_entities(session, project_id, type="work_order", limit=10_000)
    if not wos:
        return []
    traced_ids = set(
        (
            await session.execute(
                select(Edge.src_id).where(
                    Edge.project_id == project_id,
                    Edge.type == "TRACES_TO",
                    Edge.src_id.in_([w.id for w in wos]),
                )
            )
        )
        .scalars()
        .all()
    )
    return [wo for wo in wos if wo.id not in traced_ids]
