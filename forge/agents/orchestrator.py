from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.context import pack_context
from forge.agents.skills_loader import load_skill
from forge.coach.llm import parse_json_content
from forge.config import get_settings
from forge.db.models import AgentRun
from forge.graph import query as gq
from forge.graph.sync import reindex_project
from forge.llm.openai_compat import get_llm_client
from forge.services.audit import record_audit
from forge.services.work_orders import write_work_orders_batch
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path, safe_resolve


class ExtractedWorkOrder(BaseModel):
    id: str | None = None
    title: str
    status: str = "backlog"
    phase: int = 1
    order: int = 1
    traces_to: list[str] = Field(default_factory=list)
    summary: str = ""
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    implementation_plan: list[str] = Field(default_factory=list)
    blueprints: list[str] = Field(default_factory=list)
    requirements_md: str = ""


class ExtractWorkOrdersOutput(BaseModel):
    work_orders: list[ExtractedWorkOrder]


async def run_skill(
    session: AsyncSession,
    project_id: str,
    skill_id: str,
    input_data: dict[str, Any] | None = None,
    *,
    apply: bool = False,
    fixture: dict[str, Any] | Path | None = None,
    actor: str = "system",
) -> AgentRun:
    input_data = input_data or {}
    skill = load_skill(skill_id)
    run = AgentRun(
        id=uuid.uuid4(),
        project_id=project_id,
        skill=skill.id,
        status="running",
        input=input_data,
        output={},
        started_at=datetime.now(timezone.utc),
    )
    session.add(run)
    await session.flush()

    try:
        if fixture is not None:
            if isinstance(fixture, Path):
                raw = json.loads(fixture.read_text(encoding="utf-8"))
            else:
                raw = fixture
            run.model = "fixture"
        else:
            seeds = await _seed_keys(session, project_id, skill.id, input_data)
            context = await pack_context(session, project_id, seeds, depth=2)
            messages = [
                {
                    "role": "system",
                    "content": (
                        f"You are a Forge skill runner for skill `{skill.id}`.\n"
                        f"Follow the skill procedure and return ONLY valid JSON matching the output contract.\n\n"
                        f"# Skill\n{skill.body}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Project: {project_id}\n"
                        f"Input JSON:\n{json.dumps(input_data, indent=2)}\n\n"
                        f"Context:\n{context}"
                    ),
                },
            ]
            client = get_llm_client()
            settings = get_settings()
            run.model = settings.llm_model
            content = await client.complete(
                messages,
                response_format={"type": "json_object"},
            )
            raw = parse_json_content(content)

        validated = _validate_skill_output(skill.id, raw)
        run.output = validated

        if apply:
            applied = await _apply_skill_output(session, project_id, skill.id, validated)
            run.output = {**validated, "applied": applied}
            await reindex_project(session, project_id)
            await record_audit(
                session,
                project_id=project_id,
                action=f"skill.apply.{skill.id}",
                actor=actor,
                data={"run_id": str(run.id)},
            )

        run.status = "succeeded"
        run.finished_at = datetime.now(timezone.utc)
        await session.commit()
        return run
    except Exception as e:
        run.status = "failed"
        run.error = str(e)
        run.finished_at = datetime.now(timezone.utc)
        run.output = run.output or {}
        await session.commit()
        return run


async def get_run(session: AsyncSession, project_id: str, run_id: uuid.UUID) -> AgentRun | None:
    return (
        await session.execute(
            select(AgentRun).where(AgentRun.id == run_id, AgentRun.project_id == project_id)
        )
    ).scalar_one_or_none()


async def _seed_keys(
    session: AsyncSession, project_id: str, skill_id: str, input_data: dict
) -> list[str]:
    seeds: list[str] = []
    for k in ("feature", "frd", "seed", "wo_id", "blueprint"):
        if input_data.get(k):
            seeds.append(str(input_data[k]))
    for k in input_data.get("seeds") or []:
        seeds.append(str(k))
    if not seeds and skill_id in {"extract_work_orders", "draft_blueprint", "write_requirements"}:
        ents = await gq.list_entities(session, project_id, limit=50)
        for etype in ("feature_requirement", "feature_blueprint", "foundation_blueprint"):
            seeds.extend(e.external_key for e in ents if e.type == etype)
    return seeds


def _validate_skill_output(skill_id: str, raw: dict) -> dict:
    if skill_id == "extract_work_orders":
        try:
            model = ExtractWorkOrdersOutput.model_validate(raw)
        except ValidationError as e:
            raise ValueError(f"Invalid extract_work_orders output: {e}") from e
        return model.model_dump()
    # generic passthrough for other skills
    if not isinstance(raw, dict):
        raise ValueError("Skill output must be a JSON object")
    return raw


async def _apply_skill_output(
    session: AsyncSession, project_id: str, skill_id: str, output: dict
) -> dict:
    root = project_path(project_id)
    if skill_id == "extract_work_orders":
        written = write_work_orders_batch(root, output.get("work_orders") or [])
        return {"work_orders_written": written}

    if skill_id in {"write_requirements", "draft_blueprint"}:
        # generic markdown writes: { "files": [ {"path": "...", "content": "..."} ] }
        files = output.get("files") or []
        written = []
        for f in files:
            rel = f["path"]
            content = f["content"]
            path = safe_resolve(root, rel)
            write_text_atomic(path, content)
            written.append(rel)
        return {"files_written": written}

    return {"note": "no apply handler; output stored only"}
