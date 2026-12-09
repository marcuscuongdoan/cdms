"""Simplified Keycloak-style OAuth2 token endpoint + bearer check.

Short-lived access tokens (VIETFUL_ACCESS_TTL) so CDMS must handle expiry/401 + refresh.
"""
import secrets
import threading
import time

from fastapi import Header, HTTPException

from .settings import settings

_lock = threading.Lock()
_access: dict[str, float] = {}   # token -> expires_at
_refresh: dict[str, float] = {}


def _issue() -> dict:
    now = time.time()
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with _lock:
        _access[access] = now + settings.access_ttl
        _refresh[refresh] = now + settings.refresh_ttl
        # drop expired
        for d in (_access, _refresh):
            for k in [k for k, exp in d.items() if exp < now]:
                d.pop(k, None)
    return {"access_token": access, "expires_in": settings.access_ttl,
            "refresh_token": refresh, "refresh_expires_in": settings.refresh_ttl,
            "token_type": "bearer"}


def issue_token(grant_type: str, client_id: str, client_secret: str, refresh_token: str | None) -> dict:
    if client_id != settings.client_id or client_secret != settings.client_secret:
        raise HTTPException(status_code=400, detail={"code": "BadRequest", "errorMessage": "Invalid Client"})
    if grant_type == "client_credentials":
        return _issue()
    if grant_type == "refresh_token":
        with _lock:
            exp = _refresh.pop(refresh_token or "", None)
        if exp is None or exp < time.time():
            raise HTTPException(status_code=400, detail={"code": "BadRequest", "errorMessage": "Invalid refresh token"})
        return _issue()
    raise HTTPException(status_code=400, detail={"code": "BadRequest", "errorMessage": "Unsupported grant_type"})


def revoke_all() -> None:
    """Admin helper: force every client to re-authenticate (tests 401 handling)."""
    with _lock:
        _access.clear()
        _refresh.clear()


def require_token(authorization: str | None = Header(default=None)) -> None:
    if not settings.auth_required:
        return
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.split(" ", 1)[1]
    with _lock:
        exp = _access.get(token)
    if exp is None or exp < time.time():
        raise HTTPException(status_code=401, detail="Invalid or expired token")
