from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from forge.api.main import app


@pytest.mark.asyncio
async def test_health_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert "status" in body
    assert "db" in body
    assert "redis" in body


@pytest.mark.asyncio
async def test_projects_require_api_key():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/projects")
    assert r.status_code == 401
