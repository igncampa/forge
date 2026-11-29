from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.services.work_orders import (
    WorkOrderError,
    create_work_order,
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


class CreateWorkOrderBody(BaseModel):
    title: str
    wo_id: str | None = None
    status: str = "ready"
    phase: int = 1
    order: int | None = None
    assignees: list[str] = Field(default_factory=list)
    traces_to: list[str] = Field(default_factory=list)
    summary: str = ""
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    requirements_md: str = ""
    blueprints: list[str] = Field(default_factory=list)
    implementation_plan: list[str] = Field(default_factory=list)
    e2e_tests_md: str = ""


@router.post("")
async def create_wo(
    project_id: str,
    body: CreateWorkOrderBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        wo = await create_work_order(
            session,
            project_id,
            title=body.title,
            wo_id=body.wo_id,
            status=body.status,
            phase=body.phase,
            order=body.order,
            assignees=body.assignees,
            traces_to=body.traces_to,
            summary=body.summary,
            in_scope=body.in_scope,
            out_of_scope=body.out_of_scope,
            requirements_md=body.requirements_md,
            blueprints=body.blueprints,
            implementation_plan=body.implementation_plan,
            e2e_tests_md=body.e2e_tests_md,
            actor=f"api-key:{api_key[:6]}",
        )
    except WorkOrderError as e:
        code = 404 if e.code == "not_found" else 400
        raise HTTPException(
            status_code=code,
            detail={"error": {"code": e.code, "message": e.message}},
        ) from e
    return {
        "id": wo.id,
        "title": wo.title,
        "status": wo.status,
        "phase": wo.phase,
        "order": wo.order,
        "traces_to": wo.traces_to,
        "path": wo.path,
    }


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
