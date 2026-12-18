"""Límite de intentos fallidos de login (en memoria, por IP).

Tras ``login_max_attempts`` fallos dentro da xanela, a IP queda bloqueada
``login_lockout_minutes`` minutos (429 + Retry-After), aínda que acerte o contrasinal.
Un login correcto borra os fallos desa IP. O estado vive no proceso: se se executan
varios workers cada un leva a súa conta (chega para frear forza bruta; con 1 worker é exacto).
"""
from __future__ import annotations

import ipaddress
import threading
import time

from fastapi import HTTPException, Request, status

from app.settings import settings


def client_ip(request: Request) -> str:
    """IP real do cliente. Detrás de nginx/Docker (par privado/loopback) lese a última entrada de X-Forwarded-For
    (a que engade o proxy de confianza; as anteriores pode falsificalas o cliente)."""
    peer = request.client.host if request.client else "unknown"
    try:
        addr = ipaddress.ip_address(peer)
        behind_proxy = addr.is_private or addr.is_loopback
    except ValueError:
        behind_proxy = False
    if behind_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            last = forwarded.split(",")[-1].strip()
            try:
                ipaddress.ip_address(last)
                return last
            except ValueError:
                pass
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            try:
                ipaddress.ip_address(real)
                return real
            except ValueError:
                pass
    return peer


class LoginLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    def _prune(self, now: float, window: float) -> None:
        if len(self._fails) + len(self._locked_until) < 5000:
            return
        for ip in [k for k, v in self._locked_until.items() if v <= now]:
            del self._locked_until[ip]
        for ip in [k for k, v in self._fails.items() if not v or now - v[-1] > window]:
            del self._fails[ip]

    def retry_after(self, ip: str) -> int:
        """Segundos que faltan de bloqueo (0 se non está bloqueada)."""
        with self._lock:
            until = self._locked_until.get(ip)
            if until is None:
                return 0
            remaining = until - self._now()
            if remaining <= 0:
                del self._locked_until[ip]
                self._fails.pop(ip, None)
                return 0
            return int(remaining) + 1

    def failure(self, ip: str) -> None:
        window = settings.login_lockout_minutes * 60
        now = self._now()
        with self._lock:
            self._prune(now, window)
            recent = [t for t in self._fails.get(ip, []) if now - t <= window]
            recent.append(now)
            self._fails[ip] = recent
            if len(recent) >= settings.login_max_attempts:
                self._locked_until[ip] = now + window

    def success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
            self._locked_until.pop(ip, None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()
            self._locked_until.clear()


limiter = LoginLimiter()


def ensure_not_locked(request: Request) -> str:
    """Devolve a IP; lanza 429 se está bloqueada."""
    ip = client_ip(request)
    wait = limiter.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts",
            headers={"Retry-After": str(wait)},
        )
    return ip
