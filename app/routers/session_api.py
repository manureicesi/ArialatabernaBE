from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPBasicCredentials

from app.auth import check_credentials, security
from app.ratelimit import ensure_not_locked, limiter
from app.maintenance import (
    SESSION_COOKIE,
    create_session_token,
    get_maintenance_state,
    has_admin_session,
    is_secure_request,
)
from app.schemas import SessionOut, SiteStatusOut
from app.settings import settings


router = APIRouter(prefix="/api/v1")


@router.get("/status", response_model=SiteStatusOut)
def site_status(request: Request):
    """Estado público da web: o frontend úsao para decidir se mostra a páxina de mantemento."""
    enabled, message = get_maintenance_state()
    return SiteStatusOut(
        maintenance=enabled,
        message=message or None,
        adminPreview=has_admin_session(request),
    )


@router.post("/auth/session", response_model=SessionOut)
def create_session(request: Request, response: Response, credentials: HTTPBasicCredentials | None = Depends(security)):
    ip = ensure_not_locked(request)
    if credentials is None or not check_credentials(credentials.username, credentials.password):
        limiter.failure(ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
    limiter.success(ip)

    response.set_cookie(
        key=SESSION_COOKIE,
        value=create_session_token(),
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=is_secure_request(request),
        path="/",
    )
    return SessionOut(authenticated=True, username=credentials.username)


@router.get("/auth/session", response_model=SessionOut)
def get_session(request: Request):
    if has_admin_session(request):
        return SessionOut(authenticated=True, username=settings.admin_username)
    return SessionOut(authenticated=False)


@router.delete("/auth/session", response_model=SessionOut)
def delete_session(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return SessionOut(authenticated=False)
