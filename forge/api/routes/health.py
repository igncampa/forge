from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from forge.config import get_settings
from forge.db.session import async_session_factory

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict:
    db_ok = False
    redis_ok = False
    try:
        async with async_session_factory()() as session:
            await session.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    try:
        import redis.asyncio as redis

        client = redis.from_url(get_settings().redis_url)
        try:
            pong = await client.ping()
            redis_ok = bool(pong)
        finally:
            await client.aclose()
    except Exception:
        redis_ok = False

    status = "ok" if db_ok else "degraded"
    return {"status": status, "db": "ok" if db_ok else "error", "redis": "ok" if redis_ok else "error"}
