import logging
import os
import sys

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.db import Base, engine
from app.db import SessionLocal
from app.models import AppConfig
from app.routers.admin_api import router as admin_router
from app.routers.public_api import router as public_router
from app.routers.session_api import router as session_router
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
    "telefono-contacto": "",
    "mail-contacto": "@",
    "horario": "",
    "direccion": "Zona dos Viños, A Estrada",
    "url-google-maps": "",
    "url-img-hone": "",
    "url-hone": "",
    MAINTENANCE_KEY: "false",
    MAINTENANCE_MESSAGE_KEY: "",
}


@app.on_event("startup")
def _startup():
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        for key, value in DEFAULT_CONFIG.items():
            if not db.get(AppConfig, key):
                db.add(AppConfig(key=key, value=value))
        db.commit()
    finally:
        db.close()


# Rutas públicas que seguen accesibles en modo mantemento.
_MAINTENANCE_ALLOWED_PREFIXES = (
    "/api/v1/admin",
    "/api/v1/auth",
    "/api/v1/status",
    "/api/v1/config",
)


@app.middleware("http")
async def maintenance_guard(request: Request, call_next):
    path = request.url.path
    if (
        request.method != "OPTIONS"
        and path.startswith("/api/v1/")
        and not path.startswith(_MAINTENANCE_ALLOWED_PREFIXES)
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
app.include_router(public_router)
app.include_router(admin_router)
