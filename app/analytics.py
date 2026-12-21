"""Analítica propia (tipo Google Analytics, pero sen cookies nin datos persoais).

- A web pública avisa de cada páxina vista en `POST /api/v1/analytics/collect`.
- Non se garda a IP nin o user-agent: só un hash diario (IP + user-agent + sal secreto + día) para contar visitantes
  únicos dentro do mesmo día, e dispositivo/navegador/idioma/orixe en bruto.
- O admin le os datos en `GET /api/v1/admin/analytics/summary`.
"""
from __future__ import annotations

import hashlib
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.maintenance import _secret
from app.models import PageView
from app.ratelimit import client_ip

TZ = ZoneInfo("Europe/Madrid")
RETENTION_DAYS = 400

public_router = APIRouter(prefix="/api/v1/analytics")
admin_router = APIRouter(prefix="/api/v1/admin/analytics", dependencies=[Depends(require_admin)])

_BOT = re.compile(r"bot|crawl|spider|slurp|headless|preview|monitor|lighthouse|pingdom|uptime|curl|wget|python-requests|facebookexternalhit", re.I)

SECTION_BY_PATH = {
    "/": "home", "/home": "home", "/axenda": "events", "/galeria": "gallery", "/carta": "menu",
    "/reservas": "reservations", "/proxectos": "projects", "/equipo": "careers", "/traballa": "careers",
    "/legal": "legal", "/privacidade": "privacy", "/cookies": "cookies",
}


class CollectIn(BaseModel):
    path: str
    referrer: str | None = None
    lang: str | None = None


def normalize_path(raw: str) -> str | None:
    path = (urlsplit(raw or "").path or "/").strip().lower()
    if not path.startswith("/") or len(path) > 200:
        return None
    path = re.sub(r"/{2,}", "/", path)
    if len(path) > 1:
        path = path.rstrip("/")
    if path.startswith("/reservas/"):
        path = "/reservas"  # o id dunha reserva é privado
    return path


def section_of(path: str) -> str:
    return SECTION_BY_PATH.get(path, "other")


def device_of(ua: str) -> str:
    u = ua.lower()
    if "ipad" in u or "tablet" in u or ("android" in u and "mobile" not in u):
        return "tablet"
    if "mobi" in u or "iphone" in u or "android" in u:
        return "mobile"
    return "desktop"


def browser_of(ua: str) -> str:
    u = ua.lower()
    for key, name in (("edg/", "edge"), ("opr/", "opera"), ("firefox", "firefox"), ("samsungbrowser", "samsung"), ("chrome", "chrome"), ("crios", "chrome"), ("safari", "safari")):
        if key in u:
            return name
    return "other"


def _visitor(ip: str, ua: str, day: date) -> str:
    return hashlib.sha256(_secret() + f"|{day.isoformat()}|{ip}|{ua}".encode()).hexdigest()[:24]


# Antirrebote/limitación en memoria (por proceso): evita dobres chamadas e abusos.
_recent: dict[tuple[str, str], float] = {}
_hits: dict[str, list[float]] = defaultdict(list)
MAX_PER_MINUTE = 90


def _allowed(ip: str, visitor: str, path: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _hits[ip] if now - t < 60]
    if len(hits) >= MAX_PER_MINUTE:
        _hits[ip] = hits
        return False
    hits.append(now)
    _hits[ip] = hits
    if now - _recent.get((visitor, path), -10) < 3:
        return False
    _recent[(visitor, path)] = now
    if len(_recent) > 5000:
        for k in [k for k, t in _recent.items() if now - t > 10]:
            _recent.pop(k, None)
    if len(_hits) > 5000:
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
            _hits.pop(k, None)
    return True


@public_router.post("/collect", status_code=status.HTTP_204_NO_CONTENT)
def collect(payload: CollectIn, request: Request, db: Session = Depends(get_db)):
    ua = request.headers.get("user-agent", "")
    path = normalize_path(payload.path)
    if not path or not ua or _BOT.search(ua) or path in ("/crm", "/cmr") or path.startswith("/api"):
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    now = datetime.utcnow()
    day = datetime.now(TZ).date()
    ip = client_ip(request)
    visitor = _visitor(ip, ua, day)
    if not _allowed(ip, visitor, path):
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    referrer = None
    if payload.referrer:
        host = (urlsplit(payload.referrer[:500]).hostname or "").lower().removeprefix("www.")
        own = (request.headers.get("host", "").split(":")[0]).lower().removeprefix("www.")
        if host and host != own:
            referrer = host[:255]
    lang = (payload.lang or "")[:8].lower() or None
    db.add(PageView(created_at=now, day=day, path=path, section=section_of(path), visitor=visitor, referrer=referrer,
                    device=device_of(ua), browser=browser_of(ua), lang=lang))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class Row(BaseModel):
    key: str
    views: int
    visitors: int = 0


class DayRow(BaseModel):
    date: str
    views: int
    visitors: int


class Summary(BaseModel):
    days: int
    views: int
    visitors: int
    viewsPrev: int
    visitorsPrev: int
    viewsToday: int
    visitorsToday: int
    onlineNow: int
    daily: list[DayRow]
    sections: list[Row]
    pages: list[Row]
    referrers: list[Row]
    devices: list[Row]
    browsers: list[Row]
    languages: list[Row]


def _totals(db: Session, start: date, end: date) -> tuple[int, int]:
    """Visitas e visitantes (suma dos visitantes únicos de cada día) entre start e end, ambos incluídos."""
    per_day = db.execute(
        select(PageView.day, func.count(), func.count(func.distinct(PageView.visitor)))
        .where(PageView.day >= start, PageView.day <= end).group_by(PageView.day)
    ).all()
    return sum(r[1] for r in per_day), sum(r[2] for r in per_day)


def _group(db: Session, column, start: date, limit: int | None = None, empty: str = "—") -> list[Row]:
    q = (select(column, func.count().label("v"), func.count(func.distinct(PageView.visitor)).label("u"))
         .where(PageView.day >= start).group_by(column).order_by(func.count().desc()))
    if limit:
        q = q.limit(limit)
    return [Row(key=(k or empty), views=v, visitors=u) for k, v, u in db.execute(q).all()]


@admin_router.get("/summary", response_model=Summary)
def summary(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    today = datetime.now(TZ).date()
    start = today - timedelta(days=days - 1)
    prev_end, prev_start = start - timedelta(days=1), start - timedelta(days=days)

    views, visitors = _totals(db, start, today)
    views_prev, visitors_prev = _totals(db, prev_start, prev_end)
    views_today, visitors_today = _totals(db, today, today)
    online = db.execute(
        select(func.count(func.distinct(PageView.visitor))).where(PageView.created_at >= datetime.utcnow() - timedelta(minutes=5))
    ).scalar_one()

    by_day = {
        r[0]: (r[1], r[2])
        for r in db.execute(
            select(PageView.day, func.count(), func.count(func.distinct(PageView.visitor)))
            .where(PageView.day >= start).group_by(PageView.day)
        ).all()
    }
    daily = []
    for i in range(days):
        d = start + timedelta(days=i)
        v, u = by_day.get(d, (0, 0))
        daily.append(DayRow(date=d.isoformat(), views=v, visitors=u))

    return Summary(
        days=days, views=views, visitors=visitors, viewsPrev=views_prev, visitorsPrev=visitors_prev,
        viewsToday=views_today, visitorsToday=visitors_today, onlineNow=online, daily=daily,
        sections=_group(db, PageView.section, start),
        pages=_group(db, PageView.path, start, 15),
        referrers=_group(db, PageView.referrer, start, 10, empty="(directo)"),
        devices=_group(db, PageView.device, start),
        browsers=_group(db, PageView.browser, start),
        languages=_group(db, PageView.lang, start, 6, empty="—"),
    )


def purge_old_pageviews(db: Session) -> None:
    """Arranque: borra visitas de máis de RETENTION_DAYS días."""
    try:
        db.execute(delete(PageView).where(PageView.day < datetime.now(TZ).date() - timedelta(days=RETENTION_DAYS)))
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
