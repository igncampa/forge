from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from forge.config import get_settings
from forge.db.session import async_session_factory

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict:
    db_ok = False
    try:
        async with async_session_factory()() as session:
            await session.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    redis_url = get_settings().redis_url.strip()
    if not redis_url:
        redis_status = "disabled"
    else:
        redis_status = "error"
        try:
            import redis.asyncio as redis

            client = redis.from_url(redis_url)
            try:
                if await client.ping():
                    redis_status = "ok"
            finally:
                await client.aclose()
        except Exception:
            redis_status = "error"

    status = "ok" if db_ok else "degraded"
    return {"status": status, "db": "ok" if db_ok else "error", "redis": redis_status}
