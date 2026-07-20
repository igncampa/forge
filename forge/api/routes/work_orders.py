from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.services.work_orders import (
    WorkOrderError,
    get_work_order,
    list_work_orders,
    update_status,
)

router = APIRouter(
    prefix="/projects/{project_id}/work-orders",
    tags=["work-orders"],
    dependencies=[Depends(require_api_key)],
)


class StatusBody(BaseModel):
    status: str
    reason: str | None = None


@router.get("")
async def list_wos(
    project_id: str,
    status: str | None = Query(default=None),
    phase: int | None = Query(default=None),
    assignee: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    items = await list_work_orders(
        session, project_id, status=status, phase=phase, assignee=assignee
    )
    return [
        {
            "id": i.id,
            "title": i.title,
            "status": i.status,
            "phase": i.phase,
            "order": i.order,
            "assignees": i.assignees,
            "traces_to": i.traces_to,
            "path": i.path,
        }
        for i in items
    ]


@router.get("/{wo_id}")
async def get_wo(
    project_id: str, wo_id: str, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    wo = await get_work_order(session, project_id, wo_id)
    if wo is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "not_found", "message": f"{wo_id} not found"}},
        )
    return {
        "id": wo.id,
        "title": wo.title,
        "status": wo.status,
        "phase": wo.phase,
        "order": wo.order,
        "assignees": wo.assignees,
        "traces_to": wo.traces_to,
        "path": wo.path,
        "body_md": wo.body_md,
        "data": wo.data,
    }


@router.post("/{wo_id}/status")
async def set_status(
    project_id: str,
    wo_id: str,
    body: StatusBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        wo = await update_status(
            session,
            project_id,
            wo_id,
            body.status,
            actor=f"api-key:{api_key[:6]}",
            reason=body.reason,
        )
    except WorkOrderError as e:
        status = 404 if e.code == "not_found" else 400
        raise HTTPException(
            status_code=status,
            detail={"error": {"code": e.code, "message": e.message}},
        ) from e
    return {
        "id": wo.id,
        "status": wo.status,
        "title": wo.title,
        "phase": wo.phase,
    }
