from __future__ import annotations

from fastapi import Cookie, HTTPException, Request

from forge.auth.cf_access import authenticate_request
from forge.config import get_settings

COOKIE_NAME = "forge_api_key"


def valid_key(key: str | None) -> bool:
    if not key:
        return False
    return key in get_settings().api_key_list


def require_ui_auth(
    request: Request,
    forge_api_key: str | None = Cookie(default=None, alias=COOKIE_NAME),
) -> str:
    identity = authenticate_request(request)
    if identity:
        return identity
    if not valid_key(forge_api_key):
        # Handled by app exception handler → RedirectResponse
        raise HTTPException(status_code=303, headers={"Location": "/ui/login"})
    return forge_api_key or ""
