"""Fotos, galería, portadas e categorías de eventos."""

from __future__ import annotations

import io
import os
import secrets

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from PIL import Image, ImageOps
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.images import InvalidImage, process_image
from app.models import Event, EventCategory, Photo, PhotoFolder
from app.schemas import (
    CoversSet,
    EventCategoriesOrder,
    EventCategoryIn,
    EventCategoryOut,
    GalleryResponse,
    PhotoFolderCreate,
    PhotoFolderOut,
    PhotoFolderUpdate,
    PhotoOut,
    PhotosDelete,
    PhotosMove,
    PhotosVisibility,
    PhotoUpdate,
    PublicFolder,
    PublicPhoto,
)
from app.settings import settings

public_router = APIRouter(prefix="/api/v1")
admin_router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])

# As fotos nunca cambian polo seu uid, así que poden cachearse para sempre.
_IMMUTABLE = "public, max-age=31536000, immutable"


def _url(uid: str) -> str:
    return f"/api/v1/photos/{uid}/file"


def _thumb_url(uid: str) -> str:
    return f"/api/v1/photos/{uid}/thumb"


def _photo_out(p: Photo) -> PhotoOut:
    return PhotoOut(
        id=p.id,
        uid=p.uid,
        filename=p.filename,
        width=p.width,
        height=p.height,
        sizeBytes=p.size_bytes,
        folderId=p.folder_id,
        isCover=p.is_cover,
        coverOrder=p.cover_order,
        isHidden=bool(p.is_hidden),
        url=_url(p.uid),
        thumbUrl=_thumb_url(p.uid),
        createdAt=p.created_at,
    )


def _public_photo(p: Photo) -> PublicPhoto:
    return PublicPhoto(id=p.uid, folderId=p.folder_id, width=p.width, height=p.height, url=_url(p.uid), thumbUrl=_thumb_url(p.uid))


def _get_folder_or_404(db: Session, folder_id: int) -> PhotoFolder:
    folder = db.get(PhotoFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Carpeta non atopada")
    return folder


# ---------------------------------------------------------------------------
# Público
# ---------------------------------------------------------------------------

def _serve(db: Session, uid: str, request: Request, thumb: bool) -> Response:
    etag = f'"{uid}{"-t" if thumb else ""}"'
    headers = {"Cache-Control": _IMMUTABLE, "ETag": etag, "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)

    cols = (Photo.thumb, Photo.thumb_content_type) if thumb else (Photo.data, Photo.content_type)
    row = db.execute(select(*cols).where(Photo.uid == uid)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Foto non atopada")
    return Response(content=row[0], media_type=row[1], headers=headers)


@public_router.get("/photos/{uid}/file")
def photo_file(uid: str, request: Request, db: Session = Depends(get_db)):
    return _serve(db, uid, request, thumb=False)


@public_router.get("/photos/{uid}/thumb")
def photo_thumb(uid: str, request: Request, db: Session = Depends(get_db)):
    return _serve(db, uid, request, thumb=True)


@public_router.get("/photos/{uid}/icon")
def photo_icon(uid: str, request: Request, db: Session = Depends(get_db)):
    """Icona cadrada (256 px, PNG) feita co centro da foto: vale para a icona da web (favicon)."""
    etag = f'"{uid}-i"'
    headers = {"Cache-Control": "public, max-age=3600", "ETag": etag, "X-Content-Type-Options": "nosniff"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    row = db.execute(select(Photo.thumb).where(Photo.uid == uid)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Foto non atopada")
    try:
        with Image.open(io.BytesIO(row[0])) as src:
            icon = ImageOps.fit(src.convert("RGBA"), (256, 256), Image.LANCZOS, centering=(0.5, 0.5))
        buf = io.BytesIO()
        icon.save(buf, format="PNG", optimize=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail="Non se puido facer a icona") from exc
    return Response(content=buf.getvalue(), media_type="image/png", headers=headers)


@public_router.get("/gallery", response_model=GalleryResponse)
def public_gallery(db: Session = Depends(get_db)):
    """Fotos visibles: as das carpetas públicas e as que non están en ningunha carpeta."""
    folders = db.execute(
        select(PhotoFolder).where(PhotoFolder.is_public.is_(True)).order_by(PhotoFolder.position, PhotoFolder.name)
    ).scalars().all()
    public_ids = [f.id for f in folders]

    cond = Photo.folder_id.is_(None)
    if public_ids:
        cond = cond | Photo.folder_id.in_(public_ids)
    photos = db.execute(select(Photo).where(cond, Photo.in_gallery.is_(True), Photo.is_hidden.is_(False)).order_by(Photo.created_at.desc(), Photo.id.desc())).scalars().all()

    counts: dict[int, int] = {}
    for p in photos:
        if p.folder_id is not None:
            counts[p.folder_id] = counts.get(p.folder_id, 0) + 1

    visible = [f for f in folders if counts.get(f.id, 0) > 0]
    default = next((f.id for f in visible if f.is_default), None)
    return GalleryResponse(
        folders=[PublicFolder(id=f.id, name=f.name, count=counts.get(f.id, 0)) for f in visible],
        photos=[_public_photo(p) for p in photos],
        defaultFolderId=default,
    )


@public_router.get("/covers", response_model=list[PublicPhoto])
def public_covers(db: Session = Depends(get_db)):
    photos = db.execute(select(Photo).where(Photo.is_cover.is_(True), Photo.in_gallery.is_(True)).order_by(Photo.cover_order, Photo.id)).scalars().all()
    return [_public_photo(p) for p in photos]


@public_router.get("/event-categories", response_model=list[EventCategoryOut])
def public_event_categories(db: Session = Depends(get_db)):
    return _list_categories(db)


# ---------------------------------------------------------------------------
# Admin: fotos
# ---------------------------------------------------------------------------

@admin_router.get("/photos", response_model=list[PhotoOut])
def list_photos(db: Session = Depends(get_db)):
    photos = db.execute(select(Photo).where(Photo.in_gallery.is_(True)).order_by(Photo.created_at.desc(), Photo.id.desc())).scalars().all()
    return [_photo_out(p) for p in photos]


@admin_router.post("/photos", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def upload_photo(
    file: UploadFile = File(...),
    folder_id: int | None = Form(None),
    hidden: bool = Form(False),
    db: Session = Depends(get_db),
):
    if folder_id is not None:
        _get_folder_or_404(db, folder_id)

    limit = settings.max_upload_mb * 1024 * 1024
    raw = file.file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=f"A imaxe supera o límite de {settings.max_upload_mb} MB")
    if not raw:
        raise HTTPException(status_code=400, detail="Ficheiro baleiro")

    try:
        processed = process_image(raw)
    except InvalidImage as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    name = os.path.basename((file.filename or "foto").replace("\\", "/")).strip() or "foto"
    photo = Photo(
        uid=secrets.token_hex(12),
        folder_id=folder_id,
        filename=name[:255],
        content_type=processed.content_type,
        thumb_content_type=processed.thumb_content_type,
        width=processed.width,
        height=processed.height,
        size_bytes=len(processed.data),
        data=processed.data,
        thumb=processed.thumb,
        is_hidden=hidden,
    )
    db.add(photo)
    db.commit()
    db.refresh(photo)
    return _photo_out(photo)


@admin_router.put("/photos/{photo_id}", response_model=PhotoOut)
def update_photo(photo_id: int, payload: PhotoUpdate, db: Session = Depends(get_db)):
    photo = db.get(Photo, photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Foto non atopada")
    if "folderId" in payload.model_fields_set:
        if payload.folderId is not None:
            _get_folder_or_404(db, payload.folderId)
        photo.folder_id = payload.folderId
    if payload.filename is not None:
        photo.filename = payload.filename.strip()[:255] or photo.filename
    if payload.isHidden is not None:
        photo.is_hidden = payload.isHidden
    db.commit()
    db.refresh(photo)
    return _photo_out(photo)


@admin_router.post("/photos/visibility")
def set_photos_visibility(payload: PhotosVisibility, db: Session = Depends(get_db)):
    """Amosa ou agocha varias fotos da galería pública (seguen no CRM e poden usarse de portada ou icona)."""
    result = db.execute(
        update(Photo).where(Photo.id.in_(payload.ids), Photo.in_gallery.is_(True)).values(is_hidden=payload.hidden)
    )
    db.commit()
    return {"updated": result.rowcount}


@admin_router.post("/photos/move", response_model=dict)
def move_photos(payload: PhotosMove, db: Session = Depends(get_db)):
    if payload.folderId is not None:
        _get_folder_or_404(db, payload.folderId)
    result = db.execute(update(Photo).where(Photo.id.in_(payload.ids)).values(folder_id=payload.folderId))
    db.commit()
    return {"moved": result.rowcount}


@admin_router.post("/photos/delete", response_model=dict)
def delete_photos(payload: PhotosDelete, db: Session = Depends(get_db)):
    count = 0
    for photo in db.execute(select(Photo).where(Photo.id.in_(payload.ids))).scalars().all():
        db.delete(photo)
        count += 1
    db.commit()
    return {"deleted": count}


@admin_router.put("/covers", response_model=list[PhotoOut])
def set_covers(payload: CoversSet, db: Session = Depends(get_db)):
    """Define exactamente que fotos son portada e en que orde (lista baleira = ningunha)."""
    ids = list(dict.fromkeys(payload.ids))
    found = {p.id for p in db.execute(select(Photo.id).where(Photo.id.in_(ids), Photo.in_gallery.is_(True))).all()} if ids else set()
    if len(found) != len(ids):
        raise HTTPException(status_code=404, detail="Algunha foto non existe")

    db.execute(update(Photo).where(Photo.is_cover.is_(True)).values(is_cover=False, cover_order=0))
    for order, pid in enumerate(ids, start=1):
        db.execute(update(Photo).where(Photo.id == pid).values(is_cover=True, cover_order=order))
    db.commit()

    photos = db.execute(select(Photo).where(Photo.is_cover.is_(True)).order_by(Photo.cover_order)).scalars().all()
    return [_photo_out(p) for p in photos]


# ---------------------------------------------------------------------------
# Admin: carpetas
# ---------------------------------------------------------------------------

def _folder_out(f: PhotoFolder, count: int) -> PhotoFolderOut:
    return PhotoFolderOut(id=f.id, name=f.name, position=f.position, isPublic=f.is_public, isDefault=bool(f.is_default), count=count)


@admin_router.get("/photo-folders", response_model=list[PhotoFolderOut])
def list_folders(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Photo.folder_id, func.count(Photo.id)).where(Photo.in_gallery.is_(True)).group_by(Photo.folder_id)).all())
    folders = db.execute(select(PhotoFolder).order_by(PhotoFolder.position, PhotoFolder.name)).scalars().all()
    return [_folder_out(f, counts.get(f.id, 0)) for f in folders]


@admin_router.post("/photo-folders", response_model=PhotoFolderOut, status_code=status.HTTP_201_CREATED)
def create_folder(payload: PhotoFolderCreate, db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="O nome é obrigatorio")
    if db.execute(select(PhotoFolder).where(PhotoFolder.name == name)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Xa existe unha carpeta con ese nome")
    last = db.execute(select(func.max(PhotoFolder.position))).scalar() or 0
    folder = PhotoFolder(name=name, is_public=payload.isPublic, position=last + 1)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return _folder_out(folder, 0)


@admin_router.put("/photo-folders/{folder_id}", response_model=PhotoFolderOut)
def update_folder(folder_id: int, payload: PhotoFolderUpdate, db: Session = Depends(get_db)):
    folder = _get_folder_or_404(db, folder_id)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="O nome é obrigatorio")
        clash = db.execute(select(PhotoFolder).where(PhotoFolder.name == name, PhotoFolder.id != folder_id)).scalar_one_or_none()
        if clash:
            raise HTTPException(status_code=409, detail="Xa existe unha carpeta con ese nome")
        folder.name = name
    if payload.isPublic is not None:
        folder.is_public = payload.isPublic
    if payload.isDefault is not None:
        if payload.isDefault:
            db.execute(update(PhotoFolder).where(PhotoFolder.id != folder_id).values(is_default=False))
        folder.is_default = payload.isDefault
    db.commit()
    count = db.execute(select(func.count(Photo.id)).where(Photo.folder_id == folder_id, Photo.in_gallery.is_(True))).scalar() or 0
    return _folder_out(folder, count)


@admin_router.delete("/photo-folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(folder_id: int, db: Session = Depends(get_db)):
    """Borra a carpeta; as súas fotos non se perden: pasan a "sen carpeta"."""
    folder = _get_folder_or_404(db, folder_id)
    db.execute(update(Photo).where(Photo.folder_id == folder_id).values(folder_id=None))
    db.delete(folder)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Admin: categorías de eventos
# ---------------------------------------------------------------------------

def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _list_categories(db: Session) -> list[EventCategoryOut]:
    counts = dict(db.execute(select(Event.category, func.count(Event.id)).group_by(Event.category)).all())
    cats = db.execute(select(EventCategory).order_by(EventCategory.position, EventCategory.id)).scalars().all()
    return [
        EventCategoryOut(id=c.id, name=c.name, nameEs=c.name_es, nameEn=c.name_en, position=c.position, eventCount=counts.get(c.name, 0))
        for c in cats
    ]


def _category_out(db: Session, c: EventCategory) -> EventCategoryOut:
    count = db.execute(select(func.count(Event.id)).where(Event.category == c.name)).scalar() or 0
    return EventCategoryOut(id=c.id, name=c.name, nameEs=c.name_es, nameEn=c.name_en, position=c.position, eventCount=count)


@admin_router.get("/event-categories", response_model=list[EventCategoryOut])
def list_event_categories(db: Session = Depends(get_db)):
    return _list_categories(db)


@admin_router.post("/event-categories", response_model=EventCategoryOut, status_code=status.HTTP_201_CREATED)
def create_event_category(payload: EventCategoryIn, db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="O nome é obrigatorio")
    if db.execute(select(EventCategory).where(EventCategory.name == name)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Xa existe unha categoría con ese nome")
    last = db.execute(select(func.max(EventCategory.position))).scalar() or 0
    cat = EventCategory(name=name, name_es=_clean(payload.nameEs), name_en=_clean(payload.nameEn), position=last + 1)
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return _category_out(db, cat)


@admin_router.put("/event-categories/order", response_model=list[EventCategoryOut])
def reorder_event_categories(payload: EventCategoriesOrder, db: Session = Depends(get_db)):
    cats = {c.id: c for c in db.execute(select(EventCategory)).scalars().all()}
    position = 1
    for cid in payload.ids:
        if cid in cats:
            cats[cid].position = position
            position += 1
    # As que non viñan na lista quedan ao final, na orde que tiñan.
    for c in sorted((c for cid, c in cats.items() if cid not in payload.ids), key=lambda c: (c.position, c.id)):
        c.position = position
        position += 1
    db.commit()
    return _list_categories(db)


@admin_router.put("/event-categories/{category_id}", response_model=EventCategoryOut)
def update_event_category(category_id: int, payload: EventCategoryIn, db: Session = Depends(get_db)):
    cat = db.get(EventCategory, category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Categoría non atopada")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="O nome é obrigatorio")
    clash = db.execute(select(EventCategory).where(EventCategory.name == name, EventCategory.id != category_id)).scalar_one_or_none()
    if clash:
        raise HTTPException(status_code=409, detail="Xa existe unha categoría con ese nome")

    if name != cat.name:
        # Os eventos gardan o nome da categoría: ao renomear, actualízanse todos.
        db.execute(update(Event).where(Event.category == cat.name).values(category=name))
        cat.name = name
    cat.name_es = _clean(payload.nameEs)
    cat.name_en = _clean(payload.nameEn)
    db.commit()
    db.refresh(cat)
    return _category_out(db, cat)


@admin_router.delete("/event-categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event_category(category_id: int, db: Session = Depends(get_db)):
    cat = db.get(EventCategory, category_id)
    if not cat:
        raise HTTPException(status_code=404, detail="Categoría non atopada")
    used = db.execute(select(func.count(Event.id)).where(Event.category == cat.name)).scalar() or 0
    if used:
        raise HTTPException(
            status_code=409,
            detail=f"Non se pode borrar: {used} evento(s) usan esta categoría. Cámbialles a categoría primeiro.",
        )
    db.delete(cat)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
