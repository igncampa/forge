from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.graph import query as gq
from forge.graph.sync import ensure_project_row, reindex_project
from forge.vault.paths import project_path, validate_project_id
from forge.vault.templates import init_project, load_project_config

router = APIRouter(prefix="/projects", tags=["projects"], dependencies=[Depends(require_api_key)])


class CreateProjectBody(BaseModel):
    id: str
    name: str | None = None
    with_sample: bool = False
    force: bool = False


class ReindexResponse(BaseModel):
    project_id: str
    entities_upserted: int
    entities_deleted: int
    edges_created: int
    lint_issues: int
    orphans: int
    warnings: list[str]


@router.get("")
async def list_projects(session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    projects = await gq.list_projects(session)
    return [
        {
            "id": p.id,
            "name": p.name,
            "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        }
        for p in projects
    ]


@router.post("")
async def create_project(
    body: CreateProjectBody,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        validate_project_id(body.id)
        root = init_project(
            body.id, name=body.name, with_sample=body.with_sample, force=body.force
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": {"code": "invalid_id", "message": str(e)}}) from e
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail={"error": {"code": "exists", "message": str(e)}}) from e

    config = load_project_config(root)
    project = await ensure_project_row(
        session,
        body.id,
        name=(config.get("project") or {}).get("name") or body.id,
        config=config,
    )
    await session.commit()
    return {"id": project.id, "name": project.name, "path": str(root)}


@router.get("/{project_id}")
async def get_project(project_id: str, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    project = await gq.get_project(session, project_id)
    if project is None:
        # allow vault-only existence
        if not project_path(project_id).exists():
            raise HTTPException(status_code=404, detail={"error": {"code": "not_found", "message": "Project not found"}})
        return {"id": project_id, "name": project_id, "counts": {}, "path": str(project_path(project_id))}
    counts = await gq.entity_counts(session, project_id)
    return {
        "id": project.id,
        "name": project.name,
        "config": project.config_json,
        "counts": counts,
        "path": str(project_path(project_id)),
    }


@router.post("/{project_id}/reindex", response_model=ReindexResponse)
async def reindex(project_id: str, session: AsyncSession = Depends(get_db)) -> ReindexResponse:
    if not project_path(project_id).exists():
        raise HTTPException(status_code=404, detail={"error": {"code": "not_found", "message": "Vault not found"}})
    summary = await reindex_project(session, project_id)
    return ReindexResponse(
        project_id=summary.project_id,
        entities_upserted=summary.entities_upserted,
        entities_deleted=summary.entities_deleted,
        edges_created=summary.edges_created,
        lint_issues=summary.lint_issues,
        orphans=summary.orphans,
        warnings=summary.warnings,
    )


@router.get("/{project_id}/entities")
async def list_entities(
    project_id: str,
    type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    ents = await gq.list_entities(session, project_id, type=type, q=q)
    return [
        {
            "id": str(e.id),
            "type": e.type,
            "external_key": e.external_key,
            "title": e.title,
            "path": e.path,
            "version": e.version,
            "data": e.data,
        }
        for e in ents
    ]


@router.get("/{project_id}/entities/{external_key}")
async def get_entity(
    project_id: str,
    external_key: str,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ent = await gq.get_entity_by_key(session, project_id, external_key)
    if ent is None:
        raise HTTPException(status_code=404, detail={"error": {"code": "not_found", "message": "Entity not found"}})
    return {
        "id": str(ent.id),
        "type": ent.type,
        "external_key": ent.external_key,
        "title": ent.title,
        "path": ent.path,
        "version": ent.version,
        "body_md": ent.body_md,
        "data": ent.data,
    }


@router.get("/{project_id}/graph")
async def get_graph(
    project_id: str,
    seed: str = Query(...),
    depth: int = Query(1, ge=1, le=3),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    ent = await gq.get_entity_by_key(session, project_id, seed)
    if ent is None:
        raise HTTPException(status_code=404, detail={"error": {"code": "not_found", "message": "Seed not found"}})
    neigh = await gq.neighbors(session, project_id, ent.id, depth=depth)
    return {
        "seed": {
            "type": ent.type,
            "external_key": ent.external_key,
            "title": ent.title,
        },
        "neighbors": [
            {
                "direction": n.direction,
                "edge_type": n.edge_type,
                "type": n.entity.type,
                "external_key": n.entity.external_key,
                "title": n.entity.title,
            }
            for n in neigh
        ],
    }


@router.get("/{project_id}/alerts")
async def list_alerts(
    project_id: str,
    status: str = Query("open"),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    alerts = await gq.list_alerts(session, project_id, status=status)
    return [
        {
            "id": str(a.id),
            "severity": a.severity,
            "kind": a.kind,
            "message": a.message,
            "status": a.status,
            "fingerprint": a.fingerprint,
            "data": a.data,
        }
        for a in alerts
    ]
