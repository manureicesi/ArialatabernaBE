"""Imaxes dos pratos/viños: gárdanse como ficheiros (táboa photos, fóra da galería) e o item só garda a súa URL."""
from __future__ import annotations

import base64
import binascii
import logging
import re
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.images import InvalidImage, process_image
from app.models import Event, MenuItem, Photo
from app.settings import settings

log = logging.getLogger(__name__)

_DATA_URL = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,", re.IGNORECASE)
_PHOTO_URL = re.compile(r"^/api/v1/photos/([0-9a-f]{24})/(?:file|thumb)$")


def photo_url(uid: str) -> str:
    return f"/api/v1/photos/{uid}/file"


def store_menu_image(db: Session, raw: bytes, filename: str = "menu") -> Photo:
    """Valida/normaliza a imaxe e gárdaa como foto interna (non sae na galería). Fai flush, non commit."""
    processed = process_image(raw)
    photo = Photo(
        uid=secrets.token_hex(12),
        folder_id=None,
        filename=(filename or "menu")[:255],
        content_type=processed.content_type,
        thumb_content_type=processed.thumb_content_type,
        width=processed.width,
        height=processed.height,
        size_bytes=len(processed.data),
        data=processed.data,
        thumb=processed.thumb,
        in_gallery=False,
    )
    db.add(photo)
    db.flush()
    return photo


def normalize_image_url(db: Session, url: str | None) -> str | None:
    """Se `url` é unha imaxe en base64 (data URL), gárdaa como ficheiro e devolve a súa URL.

    Calquera outra cousa (URL normal, baleiro) devólvese tal cal. Se o base64 non é unha imaxe válida
    ou supera o límite de subida lánzase ValueError.
    """
    if not url or not _DATA_URL.match(url):
        return url
    limit = settings.max_upload_mb * 1024 * 1024
    b64 = url.split(",", 1)[1]
    if len(b64) > limit * 4 // 3 + 16:
        raise ValueError("Imaxe demasiado grande")
    try:
        raw = base64.b64decode(b64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Imaxe non válida") from exc
    try:
        photo = store_menu_image(db, raw)
    except InvalidImage as exc:
        raise ValueError(str(exc)) from exc
    return photo_url(photo.uid)


def release_menu_image(db: Session, url: str | None, ignore_item_id: int | None = None, ignore_event_id: int | None = None) -> None:
    """Borra a foto interna á que apuntaba `url` se xa non a usa ningún prato/viño/evento. Nunca toca fotos da galería."""
    m = _PHOTO_URL.match(url or "")
    if not m:
        return
    uid = m.group(1)
    photo = db.execute(select(Photo).where(Photo.uid == uid, Photo.in_gallery.is_(False))).scalar_one_or_none()
    if photo is None:
        return
    q = select(func.count()).select_from(MenuItem).where(MenuItem.image_url.like(f"%/api/v1/photos/{uid}/%"))
    if ignore_item_id is not None:
        q = q.where(MenuItem.id != ignore_item_id)
    qe = select(func.count()).select_from(Event).where(Event.image_url.like(f"%/api/v1/photos/{uid}/%"))
    if ignore_event_id is not None:
        qe = qe.where(Event.id != ignore_event_id)
    if db.execute(q).scalar_one() == 0 and db.execute(qe).scalar_one() == 0:
        db.delete(photo)


def migrate_menu_images(db: Session) -> None:
    """Arranque: convirte as imaxes base64 que xa hai gardadas nos items en ficheiros. Seguro de repetir."""
    try:
        ids = [i for (i,) in db.execute(select(MenuItem.id).where(MenuItem.image_url.like("data:image/%"))).all()]
    except Exception:  # noqa: BLE001
        log.exception("migrate_menu_images: could not list items")
        return
    done = 0
    for item_id in ids:
        try:
            item = db.get(MenuItem, item_id)
            new = normalize_image_url(db, item.image_url)
            item.image_url = new
            db.commit()
            done += 1
        except Exception:  # noqa: BLE001 - unha imaxe mala non debe parar o arranque
            db.rollback()
            log.exception("migrate_menu_images: item %s skipped", item_id)
    if ids:
        log.info("migrate_menu_images: %s/%s converted", done, len(ids))


_EVENT_PROXY = re.compile(r"^/api/v1/events/evt_(\d+)/image/?$")


def is_event_proxy_url(url: str | None) -> bool:
    return bool(_EVENT_PROXY.match((url or "").strip()))


def migrate_event_images(db: Session) -> None:
    """Arranque: eventos con imaxe en base64 -> ficheiro; e repara os que apuntaban á súa propia ruta /events/evt_N/image."""
    try:
        rows = db.execute(select(Event.id, Event.image_url)).all()
    except Exception:  # noqa: BLE001
        log.exception("migrate_event_images: could not list events")
        return
    urls = {i: (u or "") for i, u in rows}
    for event_id, url in rows:
        url = url or ""
        if not (url.startswith("data:image/") or is_event_proxy_url(url)):
            continue
        try:
            ev = db.get(Event, event_id)
            if is_event_proxy_url(url):
                # Resolve cadeas (evento A -> ruta do B); se é a propia, a imaxe xa estaba perdida.
                target, seen = url, {event_id}
                while is_event_proxy_url(target):
                    tid = int(_EVENT_PROXY.match(target.strip()).group(1))
                    if tid in seen or tid not in urls:
                        target = ""
                        break
                    seen.add(tid)
                    target = urls[tid]
                ev.image_url = normalize_image_url(db, target) or ""
            else:
                ev.image_url = normalize_image_url(db, url) or ""
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("migrate_event_images: event %s skipped", event_id)
