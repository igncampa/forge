from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from forge.auth.cf_access import (
    authenticate_request,
    clear_jwks_cache,
    verify_access_jwt,
)

TEAM = "igncampa.cloudflareaccess.com"
AUD = "test-audience-tag"
EMAIL = "icampabadals@gmail.com"
KID = "test-kid"


@pytest.fixture
def rsa_pair() -> tuple[Any, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk["kid"] = KID
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, jwk


def _configure(monkeypatch: pytest.MonkeyPatch, *, emails: str = EMAIL) -> None:
    monkeypatch.setenv("FORGE_CF_ACCESS_TEAM_DOMAIN", TEAM)
    monkeypatch.setenv("FORGE_CF_ACCESS_AUD", AUD)
    monkeypatch.setenv("FORGE_CF_ACCESS_ALLOWED_EMAILS", emails)
    from forge.config import get_settings

    get_settings.cache_clear()
    clear_jwks_cache()


def _patch_jwks(monkeypatch: pytest.MonkeyPatch, jwk: dict[str, Any]) -> None:
    from forge.auth import cf_access

    def fake_fetch(_team_domain: str) -> dict[str, dict[str, Any]]:
        return {jwk["kid"]: jwk}

    monkeypatch.setattr(cf_access, "fetch_jwks", fake_fetch)


def _token(private_key, *, aud=AUD, email=EMAIL, exp=None, iss=None, kid=KID, alg="RS256") -> str:
    now = int(time.time())
    claims = {
        "aud": aud,
        "email": email,
        "exp": exp if exp is not None else now + 3600,
        "iat": now,
        "iss": iss if iss is not None else f"https://{TEAM}",
    }
    headers = {"kid": kid} if kid is not None else {}
    return jwt.encode(claims, private_key, algorithm=alg, headers=headers)


def _settings():
    from forge.config import get_settings

    return get_settings()


def test_valid_token_accepted(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    email = verify_access_jwt(_token(private_key), _settings())
    assert email == EMAIL


def test_valid_token_via_header_and_cookie(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    token = _token(private_key)

    header_request = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [(b"cf-access-jwt-assertion", token.encode())]}
    )
    assert authenticate_request(header_request, _settings()) == EMAIL

    cookie_request = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [(b"cookie", f"CF_Authorization={token}".encode())]}
    )
    assert authenticate_request(cookie_request, _settings()) == EMAIL


def test_wrong_aud_rejected(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    assert verify_access_jwt(_token(private_key, aud="other-app"), _settings()) is None


def test_expired_token_rejected(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    assert verify_access_jwt(_token(private_key, exp=int(time.time()) - 60), _settings()) is None


def test_bad_signature_rejected(monkeypatch, rsa_pair):
    _private_key, jwk = rsa_pair
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    assert verify_access_jwt(_token(other_key), _settings()) is None


def test_unsigned_token_rejected(monkeypatch, rsa_pair):
    _, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    now = int(time.time())
    token = jwt.encode(
        {"aud": AUD, "email": EMAIL, "exp": now + 3600, "iss": f"https://{TEAM}"},
        key=None,
        algorithm="none",
        headers={"kid": KID},
    )
    assert verify_access_jwt(token, _settings()) is None


def test_disallowed_email_rejected(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch, emails=EMAIL)
    _patch_jwks(monkeypatch, jwk)
    assert verify_access_jwt(_token(private_key, email="stranger@example.com"), _settings()) is None


def test_email_header_alone_is_not_trusted(monkeypatch, rsa_pair):
    _, jwk = rsa_pair
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"cf-access-authenticated-user-email", EMAIL.encode())],
        }
    )
    assert authenticate_request(request, _settings()) is None


def test_feature_off_ignores_valid_token(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    monkeypatch.delenv("FORGE_CF_ACCESS_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("FORGE_CF_ACCESS_AUD", raising=False)
    monkeypatch.delenv("FORGE_CF_ACCESS_ALLOWED_EMAILS", raising=False)
    from forge.config import get_settings

    get_settings.cache_clear()
    clear_jwks_cache()
    _patch_jwks(monkeypatch, jwk)
    assert verify_access_jwt(_token(private_key), get_settings()) is None


def test_unknown_kid_refreshes_and_still_rejects_if_missing(monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    _configure(monkeypatch)
    from forge.auth import cf_access

    calls = {"n": 0}

    def fake_fetch(_team_domain: str) -> dict[str, dict[str, Any]]:
        calls["n"] += 1
        return {jwk["kid"]: jwk}

    monkeypatch.setattr(cf_access, "fetch_jwks", fake_fetch)
    token = _token(private_key, kid="unknown-kid")
    assert verify_access_jwt(token, _settings()) is None
    assert calls["n"] == 1


@pytest.fixture
async def access_client(tmp_path, monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setenv("FORGE_API_KEYS", "dev-admin-key")
    _configure(monkeypatch)
    _patch_jwks(monkeypatch, jwk)

    from forge.config import get_settings
    from forge.db import session as session_mod
    from forge.db.models import Base
    from forge.graph.sync import reindex_project
    from forge.vault.templates import init_project

    get_settings.cache_clear()
    await session_mod.dispose_engine()
    get_settings().ensure_dirs()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_mod._engine = engine
    session_mod._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    init_project("demo", with_sample=True, force=True)
    async with session_mod._session_factory() as session:
        await reindex_project(session, "demo")

    from forge.api.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, private_key

    await session_mod.dispose_engine()
    get_settings.cache_clear()
    clear_jwks_cache()


@pytest.mark.asyncio
async def test_ui_accepts_valid_access_jwt(access_client):
    client, private_key = access_client
    token = _token(private_key)
    r = await client.get("/ui/", headers={"Cf-Access-Jwt-Assertion": token}, follow_redirects=False)
    assert r.status_code == 200
    assert "Projects" in r.text


@pytest.mark.asyncio
async def test_ui_rejects_forged_header_and_falls_back_to_login(access_client):
    client, _private_key = access_client
    r = await client.get(
        "/ui/",
        headers={"Cf-Access-Jwt-Assertion": "not-a-jwt"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers.get("location") == "/ui/login"


@pytest.mark.asyncio
async def test_api_accepts_valid_access_jwt_without_api_key(access_client):
    client, private_key = access_client
    token = _token(private_key)
    r = await client.get("/projects", headers={"Cf-Access-Jwt-Assertion": token})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_api_falls_back_to_api_key_when_jwt_invalid(access_client):
    client, _private_key = access_client
    r = await client.get("/projects", headers={"Cf-Access-Jwt-Assertion": "not-a-jwt"})
    assert r.status_code == 401
    r = await client.get("/projects", headers={"X-API-Key": "dev-admin-key"})
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_feature_off_ui_and_api_use_api_key(tmp_path, monkeypatch, rsa_pair):
    private_key, jwk = rsa_pair
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGE_DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setenv("FORGE_API_KEYS", "dev-admin-key")
    monkeypatch.delenv("FORGE_CF_ACCESS_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("FORGE_CF_ACCESS_AUD", raising=False)
    from forge.config import get_settings
    from forge.db import session as session_mod
    from forge.db.models import Base

    get_settings.cache_clear()
    clear_jwks_cache()
    _patch_jwks(monkeypatch, jwk)
    await session_mod.dispose_engine()
    get_settings().ensure_dirs()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_mod._engine = engine
    session_mod._session_factory = async_sessionmaker(engine, expire_on_commit=False)

    from forge.api.main import create_app

    app = create_app()
    token = _token(private_key)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/ui/", headers={"Cf-Access-Jwt-Assertion": token}, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers.get("location") == "/ui/login"
        r = await client.get("/projects", headers={"Cf-Access-Jwt-Assertion": token})
        assert r.status_code == 401
        r = await client.get("/projects", headers={"X-API-Key": "dev-admin-key"})
        assert r.status_code == 200

    await session_mod.dispose_engine()
    get_settings.cache_clear()
