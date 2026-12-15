"""Optional X-API-Key header authentication dependency."""

from __future__ import annotations

from fastapi import Header, HTTPException, status

from backend.app.config import get_settings


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    """Enforce X-API-Key when API_KEY is configured in .env."""
    expected = get_settings().api_key
    if expected and x_api_key != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
