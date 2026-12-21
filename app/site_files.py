"""Ficheiros descargables da web (rider técnico...): o admin súbeos no CRM e a web pública ofrece a descarga."""
from __future__ import annotations

import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.models import SiteFile
from app.settings import settings

# Só estas claves se poden subir.
ALLOWED_KEYS = {"rider-tecnico"}

public_router = APIRouter(prefix="/api/v1")
admin_router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])


class SiteFileOut(BaseModel):
    key: str
    filename: str
    contentType: str
    sizeBytes: int
    url: str
    updatedAt: str


def _detect(raw: bytes) -> tuple[str, str] | None:
    """Tipo real polo contido (non polo nome nin o Content-Type que mande o cliente): (mime, extensión)."""
    if raw.startswith(b"%PDF-"):
        return "application/pdf", "pdf"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    return None


def _clean_name(name: str, ext: str) -> str:
    base = re.sub(r"[\x00-\x1f\\/:*?\"<>|]", "_", (name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]).strip(" .")
    stem = base.rsplit(".", 1)[0] if "." in base else base
    return f"{(stem or 'ficheiro')[:120]}.{ext}"


def _out(f: SiteFile) -> SiteFileOut:
    return SiteFileOut(key=f.key, filename=f.filename, contentType=f.content_type, sizeBytes=f.size_bytes,
                       url=f"/api/v1/site-files/{f.key}", updatedAt=f.updated_at.isoformat())


@public_router.get("/site-files", response_model=list[SiteFileOut])
def list_site_files(db: Session = Depends(get_db)):
    rows = db.execute(select(SiteFile).order_by(SiteFile.key)).scalars().all()  # `data` está deferred: non se le
    return [_out(r) for r in rows]


@public_router.get("/site-files/{key}")
def download_site_file(key: str, request: Request, db: Session = Depends(get_db)):
    meta = db.execute(select(SiteFile).where(SiteFile.key == key)).scalar_one_or_none()
    if meta is None:
        raise HTTPException(status_code=404, detail="Ficheiro non atopado")
    etag = f'"{meta.key}-{int(meta.updated_at.timestamp())}-{meta.size_bytes}"'
    headers = {
        "ETag": etag,
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(meta.filename)}",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    data = db.execute(select(SiteFile.data).where(SiteFile.id == meta.id)).scalar_one()
    return Response(content=data, media_type=meta.content_type, headers=headers)


@admin_router.get("/site-files", response_model=list[SiteFileOut])
def admin_list_site_files(db: Session = Depends(get_db)):
    return list_site_files(db)


@admin_router.post("/site-files/{key}", response_model=SiteFileOut)
async def upload_site_file(key: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if key not in ALLOWED_KEYS:
        raise HTTPException(status_code=404, detail="Clave non válida")
    limit = settings.max_upload_mb * 1024 * 1024
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=f"O ficheiro supera o límite de {settings.max_upload_mb} MB")
    kind = _detect(raw)
    if kind is None:
        raise HTTPException(status_code=400, detail="Só se admiten ficheiros PDF, PNG ou JPG")
    mime, ext = kind
    row = db.execute(select(SiteFile).where(SiteFile.key == key)).scalar_one_or_none()
    if row is None:
        row = SiteFile(key=key)
        db.add(row)
    row.filename = _clean_name(file.filename or "", ext)
    row.content_type = mime
    row.size_bytes = len(raw)
    row.data = raw
    db.commit()
    db.refresh(row)
    return _out(row)


@admin_router.delete("/site-files/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_site_file(key: str, db: Session = Depends(get_db)):
    row = db.execute(select(SiteFile).where(SiteFile.key == key)).scalar_one_or_none()
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
