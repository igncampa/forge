from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from forge.api.deps import get_db, require_api_key
from forge.coach.prompts import PromptError, list_prompt_status, load_system_prompt, reset_system_prompt, save_system_prompt
from forge.coach.runtime import (
    CoachError,
    apply_session,
    modes_public,
    public_view,
    reply_session,
    start_session,
)
from forge.coach.session import list_sessions, load_session
from forge.services.requirements_coach import generate_blueprints, generate_plan

router = APIRouter(
    prefix="/projects/{project_id}/coach",
    tags=["coach"],
    dependencies=[Depends(require_api_key)],
)


class StartBody(BaseModel):
    mode_id: str = "requirements"
    source_path: str | None = None  # file path, pack:<id>, or bare pack id
    source_text: str | None = None
    context_pack: str | None = None  # auto | requirements | blueprints | work_orders | …
    system_prompt: str | None = None  # session override
    skip_questions: bool = False
    fixture: dict[str, Any] | None = None


class ReplyBody(BaseModel):
    message: str
    fixture: dict[str, Any] | None = None


class ApplyBody(BaseModel):
    # FRD
    path: str | None = None
    markdown: str | None = None
    frd_markdown: str | None = None
    suggested_path: str | None = None
    # generic
    overrides: dict[str, Any] | None = None


class PromptBody(BaseModel):
    text: str


class GenerateBody(BaseModel):
    source_path: str | None = None
    source_text: str | None = None
    include_blueprints: bool = False
    apply: bool = False
    fixture: dict[str, Any] | None = None


class GenerateBlueprintsBody(BaseModel):
    source_path: str | None = None
    source_text: str | None = None
    apply: bool = False
    fixture: dict[str, Any] | None = None


def _http(e: CoachError | PromptError) -> HTTPException:
    code = e.code
    status = 404 if code == "not_found" else 400
    if code == "llm_not_configured":
        status = 503
    return HTTPException(
        status_code=status, detail={"error": {"code": code, "message": e.message}}
    )


@router.get("/modes")
async def get_modes(project_id: str) -> list[dict[str, Any]]:
    return modes_public()


@router.get("/prompts")
async def get_prompts(project_id: str) -> list[dict[str, Any]]:
    return list_prompt_status(project_id)


@router.get("/prompts/{mode_id}")
async def get_prompt(project_id: str, mode_id: str) -> dict[str, Any]:
    try:
        text, source = load_system_prompt(project_id, mode_id)
    except (PromptError, KeyError) as e:
        if isinstance(e, KeyError):
            raise HTTPException(status_code=404, detail={"error": {"code": "unknown_mode", "message": str(e)}}) from e
        raise _http(e) from e
    return {"mode_id": mode_id, "source": source, "text": text}


@router.put("/prompts/{mode_id}")
async def put_prompt(project_id: str, mode_id: str, body: PromptBody) -> dict[str, Any]:
    try:
        path = save_system_prompt(project_id, mode_id, body.text)
    except (PromptError, KeyError) as e:
        if isinstance(e, KeyError):
            raise HTTPException(status_code=404, detail={"error": {"code": "unknown_mode", "message": str(e)}}) from e
        raise _http(e) from e
    return {"mode_id": mode_id, "source": "project", "path": str(path)}


@router.delete("/prompts/{mode_id}")
async def delete_prompt(project_id: str, mode_id: str) -> dict[str, Any]:
    try:
        reset_system_prompt(project_id, mode_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail={"error": {"code": "unknown_mode", "message": str(e)}}) from e
    return {"mode_id": mode_id, "source": "default"}


@router.get("/sessions")
async def get_sessions(project_id: str) -> list[dict[str, Any]]:
    return list_sessions(project_id)


@router.get("/sessions/{session_id}")
async def get_session(project_id: str, session_id: str) -> dict[str, Any]:
    try:
        s = load_session(project_id, session_id)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "not_found", "message": f"Session {session_id} not found"}},
        ) from e
    return public_view(s)


@router.post("/sessions")
async def post_start(project_id: str, body: StartBody) -> dict[str, Any]:
    try:
        s = await start_session(
            project_id,
            body.mode_id,
            source_path=body.source_path,
            source_text=body.source_text,
            context_pack=body.context_pack,
            system_prompt_override=body.system_prompt,
            skip_questions=body.skip_questions,
            fixture=body.fixture,
        )
    except CoachError as e:
        raise _http(e) from e
    return public_view(s)


# Back-compat alias used by older clients
@router.post("/review")
async def post_review(project_id: str, body: StartBody) -> dict[str, Any]:
    if not body.mode_id:
        body.mode_id = "requirements"
    return await post_start(project_id, body)


@router.post("/sessions/{session_id}/reply")
async def post_reply(project_id: str, session_id: str, body: ReplyBody) -> dict[str, Any]:
    try:
        s = await reply_session(
            project_id, session_id, body.message, fixture=body.fixture
        )
    except CoachError as e:
        raise _http(e) from e
    return public_view(s)


@router.post("/sessions/{session_id}/apply")
async def post_apply(
    project_id: str,
    session_id: str,
    body: ApplyBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    overrides = dict(body.overrides or {})
    if body.path:
        overrides["suggested_path"] = body.path
        overrides["path"] = body.path
    if body.suggested_path:
        overrides["suggested_path"] = body.suggested_path
    if body.markdown is not None:
        overrides["frd_markdown"] = body.markdown
    if body.frd_markdown is not None:
        overrides["frd_markdown"] = body.frd_markdown
    try:
        result = await apply_session(
            session,
            project_id,
            session_id,
            overrides=overrides or None,
            actor=f"api-key:{api_key[:6]}",
        )
    except CoachError as e:
        raise _http(e) from e
    return result


@router.post("/generate-plan")
async def post_generate_plan(
    project_id: str,
    body: GenerateBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        result = await generate_plan(
            session,
            project_id,
            source_path=body.source_path,
            source_text=body.source_text,
            include_blueprints=body.include_blueprints,
            apply=body.apply,
            fixture=body.fixture,
            actor=f"api-key:{api_key[:6]}",
        )
    except CoachError as e:
        raise _http(e) from e
    return result


@router.post("/generate-blueprints")
async def post_generate_blueprints(
    project_id: str,
    body: GenerateBlueprintsBody,
    session: AsyncSession = Depends(get_db),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    try:
        result = await generate_blueprints(
            session,
            project_id,
            source_path=body.source_path,
            source_text=body.source_text,
            apply=body.apply,
            fixture=body.fixture,
            actor=f"api-key:{api_key[:6]}",
        )
    except CoachError as e:
        raise _http(e) from e
    return result
