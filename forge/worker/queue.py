from __future__ import annotations

"""Lightweight Redis job helpers.

M1 uses optional async enqueue; skills can also run in-process via the API.
"""

import json
import uuid
from typing import Any

from forge.config import get_settings

QUEUE_KEY = "forge:jobs"


async def enqueue(job_type: str, payload: dict[str, Any]) -> str:
    import redis.asyncio as redis

    job_id = str(uuid.uuid4())
    client = redis.from_url(get_settings().redis_url)
    try:
        await client.lpush(
            QUEUE_KEY,
            json.dumps({"id": job_id, "type": job_type, "payload": payload}),
        )
    finally:
        await client.aclose()
    return job_id


async def dequeue(timeout: int = 5) -> dict[str, Any] | None:
    import redis.asyncio as redis

    client = redis.from_url(get_settings().redis_url)
    try:
        item = await client.brpop(QUEUE_KEY, timeout=timeout)
        if not item:
            return None
        _key, raw = item
        return json.loads(raw)
    finally:
        await client.aclose()
