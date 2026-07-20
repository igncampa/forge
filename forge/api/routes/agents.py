from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.orchestrator import get_run, run_skill
from forge.api.deps import get_db, require_api_key

router = APIRouter(
    prefix="/projects/{project_id}/agents",
    tags=["agents"],
    dependencies=[Depends(require_api_key)],
)


class RunSkillBody(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    apply: bool = False
    fixture: dict[str, Any] | None = None


@router.post("/{skill}/runs")
async def create_run(
    project_id: str,
    skill: str,
    body: RunSkillBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    run = await run_skill(
        session,
        project_id,
        skill,
        body.input,
        apply=body.apply,
        fixture=body.fixture,
        actor=f"api-key:{api_key[:6]}",
    )
    return _run_dict(run)


@router.get("/runs/{run_id}")
async def read_run(
    project_id: str, run_id: uuid.UUID, session: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    run = await get_run(session, project_id, run_id)
    if run is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "not_found", "message": "Run not found"}},
        )
    return _run_dict(run)


def _run_dict(run) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "project_id": run.project_id,
        "skill": run.skill,
        "status": run.status,
        "input": run.input,
        "output": run.output,
        "model": run.model,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
