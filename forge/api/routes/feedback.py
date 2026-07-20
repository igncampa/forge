from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.services.feedback import (
    FeedbackError,
    create_feedback,
    create_theme,
    feedback_to_view,
    get_feedback,
    link_feedback_to_theme,
    link_theme_work_order,
    list_feedback,
    list_theme_evidence,
    list_themes,
    mark_processed,
)

# Public reporting endpoint (project scoped via path; auth via API key)
reporting_router = APIRouter(prefix="/v1/reporting", tags=["feedback-reporting"])

# Authenticated management API
router = APIRouter(
    prefix="/projects/{project_id}/feedback",
    tags=["feedback"],
    dependencies=[Depends(require_api_key)],
)
themes_router = APIRouter(
    prefix="/projects/{project_id}/themes",
    tags=["themes"],
    dependencies=[Depends(require_api_key)],
)


class ReportBody(BaseModel):
    end_user_email: str
    content: str
    # attachments ignored in M4 lite (accepted but not stored as files)


class ThemeCreateBody(BaseModel):
    title: str
    theme_type: str = "request"
    priority: str = "medium"
    brief: str = ""
    feature_area: str | None = None


class LinkFeedbackBody(BaseModel):
    feedback_number: int
    quote: str = ""
    mark_processed: bool = True


class LinkWoBody(BaseModel):
    wo_id: str


@reporting_router.post("/projects/{project_id}/feedback")
async def report_feedback(
    project_id: str,
    body: ReportBody,
    session: AsyncSession = Depends(get_db),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Ingest end-user feedback. Requires X-API-Key (same admin keys in lite mode)."""
    from forge.config import get_settings

    if not x_api_key or x_api_key not in get_settings().api_key_list:
        raise HTTPException(status_code=401, detail={"error": {"code": "unauthorized", "message": "Invalid API key"}})
    try:
        item = await create_feedback(
            session,
            project_id,
            end_user_email=body.end_user_email,
            content=body.content,
            actor=f"reporting:{x_api_key[:6]}",
        )
    except FeedbackError as e:
        raise HTTPException(status_code=400, detail={"error": {"code": e.code, "message": e.message}}) from e
    return {"feedback_number": item.number, "id": f"FB-{item.number}"}


@router.get("")
async def get_feedback_list(
    project_id: str,
    status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    items = await list_feedback(session, project_id, status=status)
    return [
        {
            "number": i.number,
            "id": f"FB-{i.number}",
            "title": i.title,
            "email": i.end_user_email,
            "status": i.status,
            "created_at": i.created_at.isoformat() if i.created_at else None,
        }
        for i in items
    ]


@router.get("/{number}")
async def get_feedback_item(
    project_id: str, number: int, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    item = await get_feedback(session, project_id, number)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": {"code": "not_found", "message": "Not found"}})
    v = feedback_to_view(item)
    return {
        "number": v.number,
        "id": v.external_key,
        "title": v.title,
        "email": v.email,
        "status": v.status,
        "content": v.content,
        "created_at": v.created_at,
    }


@router.post("/{number}/processed")
async def process_feedback(
    project_id: str,
    number: int,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        item = await mark_processed(session, project_id, number, actor=f"api-key:{api_key[:6]}")
    except FeedbackError as e:
        status = 404 if e.code == "not_found" else 400
        raise HTTPException(status_code=status, detail={"error": {"code": e.code, "message": e.message}}) from e
    return {"number": item.number, "status": item.status}


@themes_router.get("")
async def get_themes(
    project_id: str,
    status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    themes = await list_themes(session, project_id, status=status)
    return [_theme_dict(t) for t in themes]


@themes_router.post("")
async def post_theme(
    project_id: str,
    body: ThemeCreateBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    theme = await create_theme(
        session,
        project_id,
        title=body.title,
        theme_type=body.theme_type,
        priority=body.priority,
        brief=body.brief,
        feature_area=body.feature_area,
        actor=f"api-key:{api_key[:6]}",
    )
    return _theme_dict(theme)


@themes_router.post("/{theme_id}/link-feedback")
async def post_link_feedback(
    project_id: str,
    theme_id: uuid.UUID,
    body: LinkFeedbackBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        ev = await link_feedback_to_theme(
            session,
            project_id,
            theme_id=theme_id,
            feedback_number=body.feedback_number,
            quote=body.quote,
            mark_feedback_processed=body.mark_processed,
            actor=f"api-key:{api_key[:6]}",
        )
    except FeedbackError as e:
        status = 404 if e.code == "not_found" else 400
        raise HTTPException(status_code=status, detail={"error": {"code": e.code, "message": e.message}}) from e
    return {"ok": True, "evidence_id": str(ev.id), "quote": ev.quote}


@themes_router.post("/{theme_id}/link-work-order")
async def post_link_wo(
    project_id: str,
    theme_id: uuid.UUID,
    body: LinkWoBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        theme = await link_theme_work_order(
            session,
            project_id,
            theme_id,
            body.wo_id,
            actor=f"api-key:{api_key[:6]}",
        )
    except FeedbackError as e:
        status = 404 if e.code == "not_found" else 400
        raise HTTPException(status_code=status, detail={"error": {"code": e.code, "message": e.message}}) from e
    return _theme_dict(theme)


@themes_router.get("/{theme_id}/evidence")
async def get_evidence(
    project_id: str,
    theme_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = await list_theme_evidence(session, theme_id)
    return [
        {"id": str(r.id), "feedback_id": str(r.feedback_id), "quote": r.quote}
        for r in rows
    ]


def _theme_dict(t) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "number": t.number,
        "key": f"TH-{t.number}",
        "title": t.title,
        "theme_type": t.theme_type,
        "priority": t.priority,
        "status": t.status,
        "brief": t.brief,
        "feature_area": t.feature_area,
        "linked_work_orders": t.linked_work_orders or [],
    }
