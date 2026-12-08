"""Header-based token authentication (`X-App-Token`) driven by `.env`."""

from __future__ import annotations

import os
import secrets

from fastapi import Header, HTTPException, status


def get_expected_app_token() -> str:
    """Resolve configured access token from `.env` (`APP_API_TOKEN` or fallback `APP_PASSWORD`)."""
    token = os.getenv("APP_API_TOKEN", "").strip()
    if not token:
        token = os.getenv("APP_PASSWORD", "").strip()
    return token


def is_auth_enabled() -> bool:
    return bool(get_expected_app_token())


def verify_app_token(
    x_app_token: str | None = Header(default=None, alias="X-App-Token"),
) -> str:
    """FastAPI dependency enforcing `X-App-Token` when token protection is configured."""
    expected = get_expected_app_token()
    if not expected:
        return "anonymous-local"

    provided = (x_app_token or "").strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="鉴权失败：请求头缺少有效的 X-App-Token 或密钥不匹配",
        )
    return "authenticated"
