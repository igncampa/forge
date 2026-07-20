from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.index.drift import scan_drift
from forge.index.git_repo import RepoError, add_repo, list_repos, sync_all_repos, sync_repo
from forge.index.search import hybrid_search

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["repos"],
    dependencies=[Depends(require_api_key)],
)


class AddRepoBody(BaseModel):
    url: str
    branch: str = "main"
    name: str | None = None
    sync: bool = True


@router.get("/repos")
async def get_repos(project_id: str, session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    repos = await list_repos(session, project_id)
    return [_repo_dict(r) for r in repos]


@router.post("/repos")
async def create_repo(
    project_id: str,
    body: AddRepoBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        repo = await add_repo(
            session,
            project_id,
            body.url,
            branch=body.branch,
            name=body.name,
            actor=f"api-key:{api_key[:6]}",
        )
        summary = None
        if body.sync:
            summary = await sync_repo(
                session, project_id, repo.id, actor=f"api-key:{api_key[:6]}"
            )
    except RepoError as e:
        raise HTTPException(
            status_code=400, detail={"error": {"code": e.code, "message": e.message}}
        ) from e
    return {
        "repo": _repo_dict(repo),
        "index": None
        if summary is None
        else {
            "files": summary.files,
            "symbols": summary.symbols,
            "sha": summary.sha,
            "status": summary.status,
            "error": summary.error,
        },
    }


@router.post("/repos/{repo_id}/reindex")
async def reindex_repo(
    project_id: str,
    repo_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        summary = await sync_repo(
            session, project_id, repo_id, actor=f"api-key:{api_key[:6]}"
        )
    except RepoError as e:
        status = 404 if e.code == "not_found" else 400
        raise HTTPException(
            status_code=status, detail={"error": {"code": e.code, "message": e.message}}
        ) from e
    return {
        "repo_id": summary.repo_id,
        "name": summary.name,
        "files": summary.files,
        "symbols": summary.symbols,
        "sha": summary.sha,
        "status": summary.status,
        "error": summary.error,
    }


@router.post("/repos/sync")
async def sync_repos(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> list[dict[str, Any]]:
    summaries = await sync_all_repos(session, project_id, actor=f"api-key:{api_key[:6]}")
    return [
        {
            "repo_id": s.repo_id,
            "name": s.name,
            "files": s.files,
            "symbols": s.symbols,
            "status": s.status,
            "error": s.error,
        }
        for s in summaries
    ]


@router.get("/search")
async def search(
    project_id: str,
    q: str,
    limit: int = 8,
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await hybrid_search(session, project_id, q, limit=limit)


@router.post("/drift/scan")
async def drift_scan(
    project_id: str,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    report = await scan_drift(session, project_id, actor=f"api-key:{api_key[:6]}")
    return {
        "project_id": report.project_id,
        "findings": [
            {
                "check": f.check,
                "severity": f.severity,
                "message": f.message,
                "entity_key": f.entity_key,
                "data": f.data,
            }
            for f in report.findings
        ],
        "error_count": report.error_count,
        "warn_count": report.warn_count,
        "alerts_opened": report.alerts_opened,
        "alerts_resolved": report.alerts_resolved,
    }


def _repo_dict(r) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "name": r.name,
        "url": r.url,
        "branch": r.branch,
        "local_path": r.local_path,
        "status": r.status,
        "error": r.error,
        "file_count": r.file_count,
        "symbol_count": r.symbol_count,
        "last_indexed_sha": r.last_indexed_sha,
        "last_indexed_at": r.last_indexed_at.isoformat() if r.last_indexed_at else None,
    }
