from __future__ import annotations

from fastapi import Cookie, HTTPException, Request

from forge.config import get_settings

COOKIE_NAME = "forge_api_key"


def valid_key(key: str | None) -> bool:
    if not key:
        return False
    return key in get_settings().api_key_list


def require_ui_auth(forge_api_key: str | None = Cookie(default=None, alias=COOKIE_NAME)) -> str:
    if not valid_key(forge_api_key):
        # Handled by app exception handler → RedirectResponse
        raise HTTPException(status_code=303, headers={"Location": "/ui/login"})
    return forge_api_key or ""


def login_redirect_if_needed(request: Request) -> RedirectResponse | None:
    key = request.cookies.get(COOKIE_NAME)
    if not valid_key(key):
        return RedirectResponse("/ui/login", status_code=303)
    return None
