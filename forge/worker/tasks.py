from __future__ import annotations

import logging

from forge.agents.orchestrator import run_skill
from forge.db.session import async_session_factory, dispose_engine
from forge.worker.queue import dequeue

logger = logging.getLogger(__name__)


async def process_job(job: dict) -> None:
    jtype = job.get("type")
    payload = job.get("payload") or {}
    if jtype == "run_skill":
        async with async_session_factory()() as session:
            run = await run_skill(
                session,
                payload["project_id"],
                payload["skill"],
                payload.get("input") or {},
                apply=bool(payload.get("apply")),
                fixture=payload.get("fixture"),
                actor="worker",
            )
            logger.info("skill run %s status=%s", run.id, run.status)
        return
    logger.warning("unknown job type: %s", jtype)


async def worker_loop(max_jobs: int | None = None) -> None:
    processed = 0
    try:
        while max_jobs is None or processed < max_jobs:
            job = await dequeue(timeout=5)
            if job is None:
                continue
            try:
                await process_job(job)
            except Exception:
                logger.exception("job failed: %s", job.get("id"))
            processed += 1
    finally:
        await dispose_engine()
