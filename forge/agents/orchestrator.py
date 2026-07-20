from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.context import pack_context
from forge.agents.skills_loader import load_skill
from forge.config import get_settings
from forge.db.models import AgentRun
from forge.graph.sync import reindex_project
from forge.llm.base import LLMNotConfiguredError
from forge.llm.openai_compat import get_llm_client
from forge.services.audit import record_audit
from forge.services.work_orders import next_wo_id, render_work_order_markdown
from forge.vault.io import write_text_atomic
from forge.vault.paths import project_path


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


def _parse_json_content(text: str) -> dict:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    # last resort: first { to last }
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("Could not parse JSON from model output")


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
            seeds = _seed_keys(skill.id, input_data)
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
            try:
                content = await client.complete(
                    messages,
                    response_format={"type": "json_object"},
                )
            except LLMNotConfiguredError:
                raise
            raw = _parse_json_content(content)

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


def _seed_keys(skill_id: str, input_data: dict) -> list[str]:
    seeds: list[str] = []
    for k in ("feature", "frd", "seed", "wo_id", "blueprint"):
        if input_data.get(k):
            seeds.append(str(input_data[k]))
    for k in input_data.get("seeds") or []:
        seeds.append(str(k))
    if skill_id in {"extract_work_orders", "draft_blueprint", "write_requirements"}:
        if not seeds:
            seeds = ["FRD-checkout", "BP-F-checkout", "BP-G-foundation"]
    return seeds


def _validate_skill_output(skill_id: str, raw: dict) -> dict:
    if skill_id == "extract_work_orders":
        try:
            model = ExtractWorkOrdersOutput.model_validate(raw)
        except ValidationError as e:
            raise ValueError(f"Invalid extract_work_orders output: {e}") from e
        return model.model_dump()
    # generic passthrough for other skills in M1
    if not isinstance(raw, dict):
        raise ValueError("Skill output must be a JSON object")
    return raw


async def _apply_skill_output(
    session: AsyncSession, project_id: str, skill_id: str, output: dict
) -> dict:
    root = project_path(project_id)
    if skill_id == "extract_work_orders":
        written = []
        phase = 1
        for i, wo in enumerate(output.get("work_orders") or [], start=1):
            wo_id = wo.get("id") or next_wo_id(root)
            # ensure uniqueness if multiple without ids
            if any(w["id"] == wo_id for w in written):
                wo_id = next_wo_id(root)
            md = render_work_order_markdown(
                wo_id=wo_id,
                title=wo.get("title") or wo_id,
                status=wo.get("status") or "backlog",
                phase=int(wo.get("phase") or phase),
                order=int(wo.get("order") or i),
                traces_to=wo.get("traces_to") or [],
                summary=wo.get("summary") or "",
                in_scope=wo.get("in_scope") or [],
                out_of_scope=wo.get("out_of_scope") or [],
                implementation_plan=wo.get("implementation_plan") or [],
                blueprints=wo.get("blueprints") or [],
                requirements_md=wo.get("requirements_md") or "",
            )
            phase_dir = root / "work-orders" / f"phase-{int(wo.get('phase') or phase):02d}"
            phase_dir.mkdir(parents=True, exist_ok=True)
            path = phase_dir / f"{wo_id}.md"
            write_text_atomic(path, md)
            written.append({"id": wo_id, "path": str(path.relative_to(root))})
            # bump next id scan by writing file already done
        return {"work_orders_written": written}

    if skill_id in {"write_requirements", "draft_blueprint"}:
        # generic markdown writes: { "files": [ {"path": "...", "content": "..."} ] }
        files = output.get("files") or []
        written = []
        for f in files:
            rel = f["path"]
            content = f["content"]
            path = root / rel
            if not str(path.resolve()).startswith(str(root.resolve())):
                raise ValueError(f"Path escapes project: {rel}")
            write_text_atomic(path, content)
            written.append(rel)
        return {"files_written": written}

    return {"note": "no apply handler; output stored only"}
