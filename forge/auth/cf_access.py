from __future__ import annotations

import logging
import threading
from typing import Any

import httpx
import jwt
from jwt import InvalidTokenError
from jwt.algorithms import RSAAlgorithm
from starlette.requests import Request

from forge.config import Settings, get_settings

logger = logging.getLogger(__name__)

ACCESS_JWT_HEADER = "Cf-Access-Jwt-Assertion"
ACCESS_COOKIE_NAME = "CF_Authorization"
ALGORITHMS = ["RS256"]

_jwks_cache: dict[str, dict[str, dict[str, Any]]] = {}
_jwks_lock = threading.Lock()


def cf_access_enabled(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    return bool(settings.cf_access_team_domain.strip() and settings.cf_access_aud.strip())


def normalize_team_domain(raw: str) -> str:
    value = raw.strip()
    for prefix in ("https://", "http://"):
        if value.lower().startswith(prefix):
            value = value[len(prefix) :]
            break
    return value.strip().strip("/")


def issuer_for(team_domain: str) -> str:
    return f"https://{normalize_team_domain(team_domain)}"


def jwks_url_for(team_domain: str) -> str:
    return f"{issuer_for(team_domain)}/cdn-cgi/access/certs"


def allowed_email_list(settings: Settings) -> list[str]:
    return [part.strip().lower() for part in settings.cf_access_allowed_emails.split(",") if part.strip()]


def extract_access_token(request: Request) -> str | None:
    header = request.headers.get(ACCESS_JWT_HEADER)
    if header and header.strip():
        return header.strip()
    cookie = request.cookies.get(ACCESS_COOKIE_NAME)
    if cookie and cookie.strip():
        return cookie.strip()
    return None


def fetch_jwks(team_domain: str) -> dict[str, dict[str, Any]]:
    """Fetch JWKS for a team domain. Tests monkeypatch this function."""
    response = httpx.get(jwks_url_for(team_domain), timeout=5.0)
    response.raise_for_status()
    keys: dict[str, dict[str, Any]] = {}
    for jwk in response.json().get("keys", []):
        kid = jwk.get("kid")
        if isinstance(kid, str) and kid:
            keys[kid] = jwk
    return keys


def clear_jwks_cache() -> None:
    with _jwks_lock:
        _jwks_cache.clear()


def get_jwk(team_domain: str, kid: str) -> dict[str, Any] | None:
    team = normalize_team_domain(team_domain)
    with _jwks_lock:
        cached = _jwks_cache.get(team)
        if cached and kid in cached:
            return cached[kid]
    try:
        fetched = fetch_jwks(team)
    except Exception:
        logger.warning("Failed to fetch Cloudflare Access JWKS for %s", team, exc_info=True)
        return None
    with _jwks_lock:
        _jwks_cache[team] = fetched
        return fetched.get(kid)


def verify_access_jwt(token: str, settings: Settings | None = None) -> str | None:
    """Return the email from a valid Access JWT, or None if verification fails."""
    settings = settings or get_settings()
    if not cf_access_enabled(settings):
        return None
    team = normalize_team_domain(settings.cf_access_team_domain)
    audience = settings.cf_access_aud.strip()
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError:
        return None
    if header.get("alg") != "RS256":
        return None
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        return None
    jwk = get_jwk(team, kid)
    if not jwk:
        return None
    try:
        public_key = RSAAlgorithm.from_jwk(jwk)
        claims = jwt.decode(
            token,
            key=public_key,
            algorithms=ALGORITHMS,
            audience=audience,
            issuer=issuer_for(team),
            options={"require": ["exp", "aud", "iss"]},
        )
    except InvalidTokenError:
        return None
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    email = email.strip()
    allow = allowed_email_list(settings)
    if allow and email.lower() not in allow:
        return None
    return email


def authenticate_request(request: Request, settings: Settings | None = None) -> str | None:
    """Authenticate a request via Access JWT when the feature is enabled.

    Invalid or missing tokens return None so callers can fall back to API-key auth.
    The ``Cf-Access-Authenticated-User-Email`` header is never trusted.
    """
    settings = settings or get_settings()
    if not cf_access_enabled(settings):
        return None
    token = extract_access_token(request)
    if not token:
        return None
    return verify_access_jwt(token, settings)
