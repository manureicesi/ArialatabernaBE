import logging
import os
import sys

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.db import Base, engine
from app.db import SessionLocal
from app.models import AppConfig, Event, EventCategory
from sqlalchemy import select
from app.site_files import admin_router as site_files_admin_router, public_router as site_files_public_router
from app.reservation_rules import defaults as reservation_defaults
from app.analytics import admin_router as analytics_admin_router, public_router as analytics_public_router, purge_old_pageviews
from app.routers.admin_api import router as admin_router
from app.routers.public_api import router as public_router
from app.routers.session_api import router as session_router
from app.menu_images import migrate_event_images, migrate_menu_images
from app.routers.site_api import admin_router as site_admin_router, public_router as site_public_router, seed_menu_tags, seed_nav_items
from app.routers.gallery_api import admin_router as gallery_admin_router, public_router as gallery_public_router
from app.maintenance import MAINTENANCE_KEY, MAINTENANCE_MESSAGE_KEY, get_maintenance_state, has_admin_session
from app.settings import settings


def _configure_logging() -> None:
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    root = logging.getLogger()
    root.setLevel(level)

    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)

    logging.getLogger("app").setLevel(level)


_configure_logging()

app = FastAPI(title="Ariala Taberna API", version="1.0.0")

DEFAULT_CONFIG = {
    "reserva-activa": "false",
    **reservation_defaults(),
    "telefono-contacto": "",
    "mail-contacto": "@",
    "horario": "",
    "horario-cocina": "",
    "icono-web": "",
    "direccion": "Zona dos Viños, Vedra",
    "url-google-maps": "",
    "url-img-hone": "",
    "url-hone": "",
    MAINTENANCE_KEY: "false",
    MAINTENANCE_MESSAGE_KEY: "",
}


DEFAULT_EVENT_CATEGORIES = [
    "Exposición",
    "Zona dos viños",
    "Cata",
    "[·] de encontro",
    "Concerto",
    "Arte escénica",
    "Humor",
    "Palabra dita e escrita",
]


def _seed_event_categories(db) -> None:
    """Primeira vez: categorías por defecto + as que xa usen os eventos existentes (para non deixar ningunha orfa)."""
    if db.execute(select(EventCategory.id).limit(1)).first():
        return
    names = list(DEFAULT_EVENT_CATEGORIES)
    for (used,) in db.execute(select(Event.category).distinct()).all():
        if used and used not in names:
            names.append(used)
    for position, name in enumerate(names, start=1):
        db.add(EventCategory(name=name, position=position))
    db.commit()


def _add_missing_columns() -> None:
    """create_all non modifica táboas existentes: engade as columnas novas que falten (sen migracións)."""
    from sqlalchemy import inspect, text

    wanted = {
        "nav_items": [("visible", "BOOLEAN NOT NULL DEFAULT 1")],
        "photos": [("in_gallery", "BOOLEAN NOT NULL DEFAULT 1"), ("is_hidden", "BOOLEAN NOT NULL DEFAULT 0")],
        "photo_folders": [("is_default", "BOOLEAN NOT NULL DEFAULT 0")],
        "reservations": [("public_token", "VARCHAR(36) NULL")],
    }
    insp = inspect(engine)
    for table, cols in wanted.items():
        if not insp.has_table(table):
            continue
        existing = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in cols:
            if name not in existing:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _backfill_reservation_tokens(db) -> None:
    """Dá un UUID ás reservas antigas que aínda non o teñen (os enlaces vellos resv_N deixan de valer)."""
    import uuid
    from sqlalchemy import select
    from app.models import Reservation

    rows = db.execute(select(Reservation).where(Reservation.public_token.is_(None))).scalars().all()
    for r in rows:
        r.public_token = str(uuid.uuid4())
    if rows:
        db.commit()


@app.on_event("startup")
def _startup():
    Base.metadata.create_all(bind=engine)
    _add_missing_columns()

    db = SessionLocal()
    try:
        for key, value in DEFAULT_CONFIG.items():
            if not db.get(AppConfig, key):
                db.add(AppConfig(key=key, value=value))
        db.commit()

        _seed_event_categories(db)
        seed_nav_items(db)
        seed_menu_tags(db)
        migrate_menu_images(db)
        migrate_event_images(db)
        _backfill_reservation_tokens(db)
        purge_old_pageviews(db)
    finally:
        db.close()


# Rutas públicas que seguen accesibles en modo mantemento.
_MAINTENANCE_ALLOWED_PREFIXES = (
    "/api/v1/admin",
    "/api/v1/auth",
    "/api/v1/status",
    "/api/v1/config",
    "/api/v1/analytics",
)


@app.middleware("http")
async def maintenance_guard(request: Request, call_next):
    path = request.url.path
    if (
        request.method != "OPTIONS"
        and path.startswith("/api/v1/")
        and not path.startswith(_MAINTENANCE_ALLOWED_PREFIXES)
        and not (path.startswith("/api/v1/photos/") and path.endswith("/icon"))  # a icona da web tamén vale en mantemento
    ):
        enabled, message = await run_in_threadpool(get_maintenance_state)
        if enabled and not has_admin_session(request):
            return JSONResponse(
                status_code=503,
                content={"error": {"code": "MAINTENANCE", "message": message or "Web en mantemento"}},
                headers={"Retry-After": "600", "Cache-Control": "no-store"},
            )
    return await call_next(request)


origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
if origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"] ,
        allow_headers=["*"] ,
    )


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    return {"status": "ok"}


app.include_router(session_router)
app.include_router(site_public_router)
app.include_router(site_admin_router)
app.include_router(gallery_public_router)
app.include_router(gallery_admin_router)
app.include_router(analytics_public_router)
app.include_router(site_files_public_router)
app.include_router(site_files_admin_router)
app.include_router(analytics_admin_router)
app.include_router(public_router)
app.include_router(admin_router)
