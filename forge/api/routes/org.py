from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.services.cross_search import cross_project_search
from forge.services.templates_org import (
    TemplateError,
    init_from_template,
    list_org_templates,
    promote_foundations,
    promote_path,
)
from forge.graph.sync import ensure_project_row, reindex_project
from forge.vault.templates import load_project_config

router = APIRouter(prefix="/org", tags=["org"], dependencies=[Depends(require_api_key)])


class PromoteBody(BaseModel):
    project_id: str
    path: str | None = None
    template_id: str
    foundations: bool = False


class InitFromTemplateBody(BaseModel):
    project_id: str
    template_id: str
    name: str | None = None
    force: bool = False


@router.get("/templates")
async def get_templates() -> list[dict[str, Any]]:
    return list_org_templates()


@router.post("/templates/promote")
async def post_promote(body: PromoteBody) -> dict[str, Any]:
    try:
        if body.foundations:
            written = promote_foundations(body.project_id, template_id=body.template_id)
            return {"template_id": body.template_id, "written": written}
        if not body.path:
            raise TemplateError("invalid", "path is required unless foundations=true")
        dest = promote_path(body.project_id, body.path, template_id=body.template_id)
        return {"template_id": body.template_id, "dest": str(dest)}
    except TemplateError as e:
        raise HTTPException(status_code=400, detail={"error": {"code": e.code, "message": e.message}}) from e


@router.post("/templates/init-project")
async def post_init_from_template(
    body: InitFromTemplateBody,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        root = init_from_template(
            body.project_id,
            body.template_id,
            name=body.name,
            force=body.force,
        )
        config = load_project_config(root)
        await ensure_project_row(
            session,
            body.project_id,
            name=(config.get("project") or {}).get("name") or body.project_id,
            config=config,
        )
        summary = await reindex_project(session, body.project_id)
    except (TemplateError, FileExistsError, ValueError) as e:
        code = getattr(e, "code", "error")
        raise HTTPException(status_code=400, detail={"error": {"code": code, "message": str(e)}}) from e
    return {
        "project_id": body.project_id,
        "path": str(root),
        "entities": summary.entities_upserted,
    }


@router.get("/search")
async def org_search(
    q: str = Query(...),
    limit: int = Query(30, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await cross_project_search(session, q, limit=limit)
