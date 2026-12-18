"""Modo mantemento e sesión de administración.

Cando a clave de configuración ``modo-mantenimiento`` está activa, a API
pública responde 503 a calquera visitante. Os administradores que inician
sesión no CRM reciben unha cookie de sesión firmada (HttpOnly) que lles
permite seguir vendo a web con normalidade.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from fastapi import Request
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import AppConfig
from app.settings import settings


MAINTENANCE_KEY = "modo-mantenimiento"
MAINTENANCE_MESSAGE_KEY = "mensaje-mantenimiento"
SESSION_COOKIE = "ariala_admin_session"

_TRUTHY = {"true", "1", "si", "sí", "yes", "on"}
_CACHE_TTL_SECONDS = 5.0

_cache_lock = threading.Lock()
_cache: dict = {"enabled": False, "message": "", "ts": 0.0}


def parse_bool(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in _TRUTHY


def _load_state(db: Session) -> tuple[bool, str]:
    flag = db.get(AppConfig, MAINTENANCE_KEY)
    msg = db.get(AppConfig, MAINTENANCE_MESSAGE_KEY)
    return parse_bool(flag.value if flag else None), (msg.value if msg else "") or ""


def get_maintenance_state(force: bool = False) -> tuple[bool, str]:
    """Devolve (activo, mensaxe) cunha caché curta para non consultar a BD en cada petición."""
    now = time.monotonic()
    with _cache_lock:
        if not force and now - _cache["ts"] < _CACHE_TTL_SECONDS:
            return _cache["enabled"], _cache["message"]

    db = SessionLocal()
    try:
        enabled, message = _load_state(db)
    finally:
        db.close()

    with _cache_lock:
        _cache.update(enabled=enabled, message=message, ts=now)
    return enabled, message


def invalidate_maintenance_cache() -> None:
    with _cache_lock:
        _cache["ts"] = 0.0


# --- Sesión de administración (token firmado) ---

def _secret() -> bytes:
    base = settings.session_secret or f"{settings.admin_username}:{settings.admin_password}"
    return hashlib.sha256(f"ariala-session:{base}".encode()).digest()


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def create_session_token() -> str:
    expires = int(time.time()) + settings.session_ttl_hours * 3600
    payload = f"{expires}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(payload)}"


def verify_session_token(token: str | None) -> bool:
    if not token:
        return False
    try:
        expires_raw, nonce, signature = token.split(".")
        expires = int(expires_raw)
    except ValueError:
        return False
    if expires < time.time():
        return False
    return hmac.compare_digest(signature, _sign(f"{expires_raw}.{nonce}"))


def has_admin_session(request: Request) -> bool:
    return verify_session_token(request.cookies.get(SESSION_COOKIE))


def is_secure_request(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"
