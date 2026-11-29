from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db.models import Alert, Entity, Edge, Project
from forge.graph.schema import FILE_BACKED_TYPES
from forge.lint.rules import lint_vault
from forge.vault.parser import ParseResult, parse_vault
from forge.vault.paths import project_path
from forge.vault.templates import load_project_config


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class ReindexSummary:
    project_id: str
    entities_upserted: int = 0
    entities_deleted: int = 0
    edges_created: int = 0
    lint_issues: int = 0
    warnings: list[str] = field(default_factory=list)
    orphans: int = 0


async def ensure_project_row(
    session: AsyncSession,
    project_id: str,
    *,
    name: str | None = None,
    config: dict | None = None,
) -> Project:
    result = await session.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if project is None:
        project = Project(
            id=project_id,
            name=name or project_id,
            config_json=config or {},
        )
        session.add(project)
    else:
        if name:
            project.name = name
        if config is not None:
            project.config_json = config
        project.updated_at = datetime.now(timezone.utc)
    await session.flush()
    return project


async def reindex_project(session: AsyncSession, project_id: str) -> ReindexSummary:
    root = project_path(project_id)
    summary = ReindexSummary(project_id=project_id)
    if not root.exists():
        summary.warnings.append(f"Project vault not found: {root}")
        return summary

    config = load_project_config(root)
    proj_meta = config.get("project") or {}
    name = proj_meta.get("name") or project_id
    await ensure_project_row(session, project_id, name=name, config=config)

    parsed: ParseResult = parse_vault(root)
    summary.warnings.extend(parsed.warnings)

    # Lint → alerts
    issues = lint_vault(root)
    summary.lint_issues = len(issues)
    await _sync_lint_alerts(session, project_id, issues)

    # Existing entities map
    existing_rows = (
        await session.execute(select(Entity).where(Entity.project_id == project_id))
    ).scalars().all()
    existing: dict[tuple[str, str], Entity] = {(e.type, e.external_key): e for e in existing_rows}
    seen_keys: set[tuple[str, str]] = set()

    key_to_id: dict[str, uuid.UUID] = {}  # external_key -> id (last wins; prefer exact type resolve)
    typed_key_to_id: dict[tuple[str, str], uuid.UUID] = {}

    for pe in parsed.entities:
        key = (pe.type, pe.external_key)
        seen_keys.add(key)
        body_hash = _hash(pe.body_md)
        if key in existing:
            ent = existing[key]
            if ent.content_hash != body_hash:
                ent.version += 1
                ent.content_hash = body_hash
            ent.path = pe.path
            ent.title = pe.title
            ent.body_md = pe.body_md
            ent.data = pe.data
            ent.updated_at = datetime.now(timezone.utc)
        else:
            ent = Entity(
                id=uuid.uuid4(),
                project_id=project_id,
                type=pe.type,
                external_key=pe.external_key,
                path=pe.path,
                title=pe.title,
                body_md=pe.body_md,
                data=pe.data,
                version=1,
                content_hash=body_hash,
            )
            session.add(ent)
            existing[key] = ent
        summary.entities_upserted += 1
        typed_key_to_id[key] = ent.id
        key_to_id[pe.external_key] = ent.id

    await session.flush()

    # Delete missing file-backed entities
    for key, ent in list(existing.items()):
        if key in seen_keys:
            continue
        if ent.type in FILE_BACKED_TYPES:
            await session.delete(ent)
            summary.entities_deleted += 1
            existing.pop(key, None)
            typed_key_to_id.pop(key, None)

    await session.flush()

    # Rebuild edges from vault parse (M0 only stores auto-generated edges)
    await session.execute(delete(Edge).where(Edge.project_id == project_id))

    def resolve(key: tuple[str, str]) -> uuid.UUID | None:
        type_hint, external = key
        if type_hint != "*" and (type_hint, external) in typed_key_to_id:
            return typed_key_to_id[(type_hint, external)]
        # search by external key only
        if external in key_to_id:
            return key_to_id[external]
        # try type scan
        for (t, k), eid in typed_key_to_id.items():
            if k == external:
                return eid
        return None

    seen_edges: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
    for edge in parsed.edges:
        src = resolve(edge.src_key)
        dst = resolve(edge.dst_key)
        if src is None or dst is None:
            summary.warnings.append(
                f"Unresolved edge {edge.type}: {edge.src_key} -> {edge.dst_key}"
            )
            continue
        edge_key = (src, dst, edge.type)
        if edge_key in seen_edges:
            continue
        seen_edges.add(edge_key)
        session.add(
            Edge(
                id=uuid.uuid4(),
                project_id=project_id,
                src_id=src,
                dst_id=dst,
                type=edge.type,
                data={**edge.data, "auto": True},
            )
        )
        summary.edges_created += 1

    await session.flush()

    # Orphan WOs
    orphans = await _orphan_work_orders(session, project_id)
    summary.orphans = len(orphans)
    await _sync_orphan_alerts(session, project_id, orphans)

    await session.commit()
    return summary


async def _orphan_work_orders(session: AsyncSession, project_id: str) -> list[Entity]:
    wos = (
        await session.execute(
            select(Entity).where(Entity.project_id == project_id, Entity.type == "work_order")
        )
    ).scalars().all()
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


async def _sync_lint_alerts(session: AsyncSession, project_id: str, issues: list) -> None:
    # resolve previous lint alerts then insert open ones
    existing = (
        await session.execute(
            select(Alert).where(
                Alert.project_id == project_id,
                Alert.kind == "lint",
                Alert.status == "open",
            )
        )
    ).scalars().all()
    new_fps = set()
    for issue in issues:
        fp = f"lint:{issue.code}:{issue.path}:{issue.entity_key or ''}"
        new_fps.add(fp)
        found = next((a for a in existing if a.fingerprint == fp), None)
        if found:
            found.message = issue.message
            found.severity = issue.severity
            found.data = {"code": issue.code, "path": issue.path}
        else:
            session.add(
                Alert(
                    id=uuid.uuid4(),
                    project_id=project_id,
                    severity=issue.severity,
                    kind="lint",
                    message=issue.message,
                    fingerprint=fp,
                    data={"code": issue.code, "path": issue.path, "entity_key": issue.entity_key},
                    status="open",
                )
            )
    for alert in existing:
        if alert.fingerprint not in new_fps:
            alert.status = "resolved"
            alert.resolved_at = datetime.now(timezone.utc)
    await session.flush()


async def _sync_orphan_alerts(
    session: AsyncSession, project_id: str, orphans: list[Entity]
) -> None:
    existing = (
        await session.execute(
            select(Alert).where(
                Alert.project_id == project_id,
                Alert.kind == "orphan",
                Alert.status == "open",
            )
        )
    ).scalars().all()
    new_fps = set()
    for wo in orphans:
        fp = f"orphan:{wo.external_key}"
        new_fps.add(fp)
        if any(a.fingerprint == fp for a in existing):
            continue
        session.add(
            Alert(
                id=uuid.uuid4(),
                project_id=project_id,
                severity="warn",
                kind="orphan",
                message=f"Work order {wo.external_key} has no TRACES_TO edges",
                entity_id=wo.id,
                fingerprint=fp,
                data={"external_key": wo.external_key},
                status="open",
            )
        )
    for alert in existing:
        if alert.fingerprint not in new_fps:
            alert.status = "resolved"
            alert.resolved_at = datetime.now(timezone.utc)
    await session.flush()
