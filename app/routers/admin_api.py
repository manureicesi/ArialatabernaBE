from __future__ import annotations

import base64
import logging

from datetime import datetime, timedelta

import os

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.models import AppConfig, MenuItem, MenuItemType, ProjectContact, ScheduleDay, ServiceWindow, Event, Reservation, ReservationStatus, Customer
from app.models import MenuCategory, MenuCategoryI18n
from app.images import InvalidImage
from app.menu_images import is_event_proxy_url, normalize_image_url, photo_url, release_menu_image, store_menu_image
from app.settings import settings
from app.reservation_rules import K_MAX_PARTY, K_MIN_PARTY, RULE_KEYS, check_consistency, validate_rule
from app.routers.public_api import upsert_customer
from app.reservation_rules import load_rules
from app.routers.site_api import _item_count, seed_menu_tags
from app.schemas import (
    ConfigItem,
    CustomerOut,
    ProjectContactAdminItem,
    ProjectContactAdminListResponse,
    ProjectContactAdminStatsResponse,
    AdminFoodCreate,
    AdminWineCreate,
    AdminFoodUpdate,
    AdminWineUpdate,
    MenuCategoryCreate,
    MenuCategoryItem,
    EventAdminListItem,
    EventAdminListResponse,
    EventCreate,
    EventUpdate,
    EventCreateResponse,
    ReservationOut,
    ReservationAdminCreate,
    ReservationCustomer,
    CancelReservation,
)
from app.utils import eur_to_cents, event_public_id, reservation_public_id
from app.mailer import send_templated_email_async
from app.maintenance import invalidate_maintenance_cache


_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])


@router.get("/config", response_model=list[ConfigItem])
def list_config(db: Session = Depends(get_db)):
    items = db.execute(select(AppConfig)).scalars().all()
    return [ConfigItem(key=i.key, value=i.value) for i in items]


@router.put("/config/{key}", response_model=ConfigItem)
def set_config(key: str, payload: ConfigItem, db: Session = Depends(get_db)):
    if key != payload.key:
        raise HTTPException(status_code=400, detail="Key mismatch")

    value = payload.value
    if key in RULE_KEYS:
        try:
            value = validate_rule(key, value)
            current = {k: v for k, v in db.execute(select(AppConfig.key, AppConfig.value).where(AppConfig.key.in_([K_MIN_PARTY, K_MAX_PARTY]))).all()}
            current[key] = value
            check_consistency(current)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    item = db.execute(select(AppConfig).where(AppConfig.key == key)).scalar_one_or_none()
    if not item:
        item = AppConfig(key=key, value=value)
    else:
        item.value = value

    db.add(item)
    db.commit()
    db.refresh(item)
    invalidate_maintenance_cache()
    return ConfigItem(key=item.key, value=item.value)


def _image_or_400(db: Session, url: str | None) -> str | None:
    """Imaxes en base64 -> ficheiro interno; o item só garda a URL."""
    try:
        return normalize_image_url(db, url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/menu/image", status_code=status.HTTP_201_CREATED)
def upload_menu_image(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Sube a foto dun prato/viño. Devolve a URL interna para poñela en `imageUrl`; non sae na galería."""
    limit = settings.max_upload_mb * 1024 * 1024
    raw = file.file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=f"A imaxe supera o límite de {settings.max_upload_mb} MB")
    if not raw:
        raise HTTPException(status_code=400, detail="Ficheiro baleiro")
    name = os.path.basename((file.filename or "menu").replace("\\", "/")).strip() or "menu"
    try:
        photo = store_menu_image(db, raw, name)
    except InvalidImage as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    db.commit()
    return {"url": photo_url(photo.uid), "thumbUrl": f"/api/v1/photos/{photo.uid}/thumb"}


@router.post("/menu/food", status_code=status.HTTP_201_CREATED)
def create_food(payload: AdminFoodCreate, db: Session = Depends(get_db)):
    item = MenuItem(
        type=MenuItemType.FOOD,
        name=payload.name,
        description=payload.description,
        category=payload.category,
        price_cents=eur_to_cents(payload.price),
        image_url=_image_or_400(db, payload.imageUrl),
        is_active=True,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": f"food_{item.id}"}


@router.post("/menu/wines", status_code=status.HTTP_201_CREATED)
def create_wine(payload: AdminWineCreate, db: Session = Depends(get_db)):
    item = MenuItem(
        type=MenuItemType.WINE,
        name=payload.name,
        description=payload.description,
        category=payload.category,
        region=payload.region,
        wine_type=payload.wineType,
        grapes=payload.grapes,
        glass_price_cents=eur_to_cents(payload.glassPrice),
        bottle_price_cents=eur_to_cents(payload.bottlePrice),
        image_url=_image_or_400(db, payload.imageUrl),
        is_active=True,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": f"wine_{item.id}"}


@router.post("/menu/categories", status_code=status.HTTP_201_CREATED)
def create_menu_category(payload: MenuCategoryCreate, db: Session = Depends(get_db)):
    if payload.subcategory is None:
        existing = (
            db.execute(
                select(MenuCategory).where(
                    MenuCategory.category == payload.category,
                    MenuCategory.subcategory.is_(None),
                )
            )
            .scalars()
            .first()
        )
        if existing:
            existing.orden = payload.orden
            db.add(existing)
            db.commit()
            return {"id": existing.id}

        cat = MenuCategory(category=payload.category, subcategory=None, orden=payload.orden, parent_id=None)
        db.add(cat)
        db.commit()
        db.refresh(cat)
        return {"id": cat.id}

    parent = (
        db.execute(
            select(MenuCategory).where(
                MenuCategory.category == payload.category,
                MenuCategory.subcategory.is_(None),
            )
        )
        .scalars()
        .first()
    )
    if not parent:
        raise HTTPException(status_code=400, detail="Parent category does not exist")

    existing = (
        db.execute(
            select(MenuCategory).where(
                MenuCategory.category == payload.category,
                MenuCategory.subcategory == payload.subcategory,
            )
        )
        .scalars()
        .first()
    )
    if existing:
        existing.orden = payload.orden
        existing.parent_id = parent.id
        db.add(existing)
        db.commit()
        return {"id": existing.id}

    sub = MenuCategory(
        category=payload.category,
        subcategory=payload.subcategory,
        orden=payload.orden,
        parent_id=parent.id,
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return {"id": sub.id}


@router.get("/menu/categories", response_model=list[MenuCategoryItem])
def list_menu_categories(db: Session = Depends(get_db)):
    seed_menu_tags(db)  # etiquetas xa usadas por pratos/viños pero aínda sen fila
    rows = db.execute(select(MenuCategory).order_by(MenuCategory.orden.asc(), MenuCategory.id.asc())).scalars().all()

    _i18n = {t.category_id: (t.name_es, t.name_en) for t in db.execute(select(MenuCategoryI18n)).scalars().all()}
    parents = [r for r in rows if r.parent_id is None]
    children_by_parent: dict[int, list[MenuCategory]] = {}
    for r in rows:
        if r.parent_id is not None:
            children_by_parent.setdefault(r.parent_id, []).append(r)

    out: list[MenuCategoryItem] = []
    for p in sorted(parents, key=lambda x: (x.orden, x.id)):
        kids = sorted(children_by_parent.get(p.id, []), key=lambda x: (x.orden, x.id))
        out.append(
            MenuCategoryItem(
                id=p.id,
                category=p.category,
                subcategory=None,
                orden=p.orden,
                children=[
                    MenuCategoryItem(id=k.id, category=k.category, subcategory=k.subcategory, orden=k.orden, nameEs=_i18n.get(k.id, (None, None))[0], nameEn=_i18n.get(k.id, (None, None))[1], itemCount=_item_count(db, p, k.subcategory or ""), children=[])
                    for k in kids
                ],
            )
        )

    return out


@router.delete("/menu/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_menu_item(item_id: str, db: Session = Depends(get_db)):
    if "_" not in item_id:
        raise HTTPException(status_code=404, detail="Not found")

    prefix, raw_id = item_id.split("_", 1)
    if prefix == "food":
        expected_type = MenuItemType.FOOD
    elif prefix == "wine":
        expected_type = MenuItemType.WINE
    else:
        raise HTTPException(status_code=404, detail="Not found")

    try:
        db_id = int(raw_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    item = db.execute(select(MenuItem).where(MenuItem.id == db_id, MenuItem.type == expected_type)).scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Not found")

    old_url = item.image_url
    db.delete(item)
    db.flush()
    release_menu_image(db, old_url)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/menu/{item_id}")
def update_menu_item(item_id: str, payload: AdminFoodUpdate | AdminWineUpdate, db: Session = Depends(get_db)):
    if "_" not in item_id:
        raise HTTPException(status_code=404, detail="Not found")

    prefix, raw_id = item_id.split("_", 1)
    if prefix == "food":
        expected_type = MenuItemType.FOOD
        if isinstance(payload, AdminWineUpdate):
            raise HTTPException(status_code=400, detail="Invalid payload")
    elif prefix == "wine":
        expected_type = MenuItemType.WINE
        if isinstance(payload, AdminFoodUpdate):
            raise HTTPException(status_code=400, detail="Invalid payload")
    else:
        raise HTTPException(status_code=404, detail="Not found")

    try:
        db_id = int(raw_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    item = db.execute(select(MenuItem).where(MenuItem.id == db_id, MenuItem.type == expected_type)).scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Not found")

    def _should_update(field_name: str) -> bool:
        return field_name in payload.model_fields_set and getattr(payload, field_name) is not None

    if _should_update("name"):
        item.name = payload.name
    if _should_update("description"):
        item.description = payload.description
    if _should_update("imageUrl"):
        old_url = item.image_url
        item.image_url = _image_or_400(db, payload.imageUrl)
        if old_url != item.image_url:
            db.flush()
            release_menu_image(db, old_url, ignore_item_id=item.id)
    if _should_update("isActive"):
        item.is_active = payload.isActive

    if expected_type == MenuItemType.FOOD:
        if _should_update("category"):
            item.category = payload.category
        if _should_update("price"):
            item.price_cents = eur_to_cents(payload.price)
    else:
        if _should_update("category"):
            item.category = payload.category
        if _should_update("region"):
            item.region = payload.region
        if _should_update("wineType"):
            item.wine_type = payload.wineType
        if _should_update("grapes"):
            item.grapes = payload.grapes
        if _should_update("glassPrice"):
            item.glass_price_cents = eur_to_cents(payload.glassPrice)
        if _should_update("bottlePrice"):
            item.bottle_price_cents = eur_to_cents(payload.bottlePrice)

    db.add(item)
    db.commit()
    return {"status": "updated"}


@router.post("/schedule/day", status_code=status.HTTP_201_CREATED)
def upsert_schedule_day(date: str, open: bool = True, note: str | None = None, db: Session = Depends(get_db)):
    try:
        if len(date) == 10 and date[2] == "-" and date[5] == "-":
            date = datetime.strptime(date, "%d-%m-%Y").strftime("%Y-%m-%d")
        else:
            date = datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")

    day = db.execute(select(ScheduleDay).where(ScheduleDay.date == date)).scalar_one_or_none()
    if not day:
        day = ScheduleDay(date=date, open=open, note=note)
    else:
        day.open = open
        day.note = note

    db.add(day)
    db.commit()
    db.refresh(day)
    return {"date": day.date, "open": day.open}


@router.post("/schedule/window", status_code=status.HTTP_201_CREATED)
def add_service_window(date: str, start: str, end: str, db: Session = Depends(get_db)):
    try:
        if len(date) == 10 and date[2] == "-" and date[5] == "-":
            date = datetime.strptime(date, "%d-%m-%Y").strftime("%Y-%m-%d")
        else:
            date = datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")

    day = db.execute(select(ScheduleDay).where(ScheduleDay.date == date)).scalar_one_or_none()
    if not day:
        day = ScheduleDay(date=date, open=True)
        db.add(day)
        db.commit()
        db.refresh(day)

    window = ServiceWindow(day_id=day.id, start=start, end=end)
    db.add(window)
    db.commit()
    db.refresh(window)
    return {"id": window.id}


@router.delete("/schedule/windows", status_code=status.HTTP_204_NO_CONTENT)
def delete_service_windows(date: str, db: Session = Depends(get_db)):
    try:
        if len(date) == 10 and date[2] == "-" and date[5] == "-":
            date = datetime.strptime(date, "%d-%m-%Y").strftime("%Y-%m-%d")
        else:
            date = datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")

    day = db.execute(select(ScheduleDay).where(ScheduleDay.date == date)).scalar_one_or_none()
    if not day:
        raise HTTPException(status_code=404, detail="Not found")

    for w in list(day.windows):
        db.delete(w)

    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _reservation_to_out(r: Reservation) -> ReservationOut:
    return ReservationOut(
        id=reservation_public_id(r.id),
        status=r.status.value,
        date=r.date,
        time=r.time,
        partySize=r.party_size,
        customer=ReservationCustomer(name=r.customer_name, phone=r.customer_phone, email=r.customer_email),
        notes=r.notes,
        createdAt=r.created_at,
    )


def _like_escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/reservations", response_model=list[ReservationOut])
def list_reservations_from_today(
    limit: int = 100,
    offset: int = 0,
    q: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    date_from: str | None = None,
    date_to: str | None = None,
    scope: str = "upcoming",
    order: str = "asc",
    db: Session = Depends(get_db),
):
    """Reservas con buscador.

    - `scope`: `upcoming` (de hoxe en diante, o por defecto), `past` (anteriores a hoxe) ou `all`.
    - `date_from` / `date_to` (YYYY-MM-DD) acoutan por data e teñen prioridade sobre `scope`.
    - `q`: texto en nome, teléfono, correo, observacións ou código (resv_12 / 12).
    - `status`: PENDING, CONFIRMED, CANCELLED, REJECTED.
    - `order`: `asc` ou `desc` (por data e hora).
    """
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="Invalid limit")
    if offset < 0:
        raise HTTPException(status_code=400, detail="Invalid offset")
    if scope not in ("upcoming", "past", "all") or order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="Invalid filter")
    for d in (date_from, date_to):
        if d is not None:
            try:
                datetime.strptime(d, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid date")

    today = datetime.utcnow().strftime("%Y-%m-%d")
    stmt = select(Reservation)

    if date_from or date_to:
        if date_from:
            stmt = stmt.where(Reservation.date >= date_from)
        if date_to:
            stmt = stmt.where(Reservation.date <= date_to)
    elif scope == "upcoming":
        stmt = stmt.where(Reservation.date >= today)
    elif scope == "past":
        stmt = stmt.where(Reservation.date < today)

    if status_filter:
        try:
            stmt = stmt.where(Reservation.status == ReservationStatus(status_filter.upper()))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")

    term = (q or "").strip()
    if term:
        like = f"%{_like_escape(term)}%"
        conds = [
            Reservation.customer_name.ilike(like, escape="\\"),
            Reservation.customer_phone.ilike(like, escape="\\"),
            Reservation.customer_email.ilike(like, escape="\\"),
            Reservation.notes.ilike(like, escape="\\"),
        ]
        digits = term.lower().removeprefix("resv_")
        if digits.isdigit():
            conds.append(Reservation.id == int(digits))
        stmt = stmt.where(or_(*conds))

    if order == "desc":
        stmt = stmt.order_by(Reservation.date.desc(), Reservation.time.desc(), Reservation.id.desc())
    else:
        stmt = stmt.order_by(Reservation.date.asc(), Reservation.time.asc(), Reservation.id.asc())

    rows = db.execute(stmt.offset(offset).limit(limit)).scalars().all()
    return [_reservation_to_out(r) for r in rows]


def _send_confirmation_email(db: Session, r: Reservation) -> None:
    if not r.customer_email:
        return
    base_url = None
    try:
        cfg = db.get(AppConfig, "url-hone")
        if cfg and cfg.value and cfg.value.strip():
            base_url = cfg.value.strip().rstrip("/")
    except Exception:
        base_url = None
    manage_path = f"/reservas/{reservation_public_id(r.id)}"
    manage_url = f"{base_url}{manage_path}" if base_url else manage_path

    ctx = {
        "reservation_id": reservation_public_id(r.id),
        "date": r.date,
        "time": r.time,
        "party_size": r.party_size,
        "customer_name": r.customer_name,
        "manage_url": manage_url,
    }
    send_templated_email_async(
        to=r.customer_email,
        subject=f"Reserva confirmada {ctx['reservation_id']}",
        template_base="reservation_confirmed_customer",
        context=ctx,
    )


@router.post("/reservations", response_model=ReservationOut, status_code=status.HTTP_201_CREATED)
def create_reservation_admin(payload: ReservationAdminCreate, db: Session = Depends(get_db)):
    """Crea unha reserva desde o CRM. Por defecto queda confirmada e respecta o máximo por slot
    (409 se está cheo; con `ignoreLimits` créase igualmente). Non se aplican antelación nin horizonte de días."""
    name = (payload.customer.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="O nome é obrigatorio")
    if not payload.ignoreLimits:
        rules = load_rules(db)
        active = [ReservationStatus.PENDING, ReservationStatus.CONFIRMED]
        count = db.execute(
            select(func.count(Reservation.id)).where(Reservation.date == payload.date, Reservation.time == payload.time, Reservation.status.in_(active))
        ).scalar_one()
        if int(count) >= rules.max_per_slot:
            raise HTTPException(status_code=409, detail="Slot is full")
        if rules.max_people_per_slot:
            people = db.execute(
                select(func.coalesce(func.sum(Reservation.party_size), 0)).where(
                    Reservation.date == payload.date, Reservation.time == payload.time, Reservation.status.in_(active)
                )
            ).scalar_one()
            if int(people) + payload.partySize > rules.max_people_per_slot:
                raise HTTPException(status_code=409, detail="Slot is full")

    r = Reservation(
        date=payload.date,
        time=payload.time,
        party_size=payload.partySize,
        customer_name=name,
        customer_phone=(payload.customer.phone or "").strip() or None,
        customer_email=str(payload.customer.email) if payload.customer.email else None,
        notes=(payload.notes or "").strip() or None,
        status=ReservationStatus[payload.status],
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    upsert_customer(db, r)
    db.refresh(r)
    if r.status == ReservationStatus.CONFIRMED and payload.sendEmail:
        _send_confirmation_email(db, r)
    return _reservation_to_out(r)


@router.post("/reservations/{reservation_id}/confirm", response_model=ReservationOut)
def confirm_reservation(reservation_id: str, db: Session = Depends(get_db)):
    if not reservation_id.startswith("resv_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(reservation_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    r = db.execute(select(Reservation).where(Reservation.id == db_id)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Not found")

    if r.status in [ReservationStatus.CANCELLED, ReservationStatus.REJECTED]:
        raise HTTPException(status_code=409, detail="Reservation cannot be confirmed")

    r.status = ReservationStatus.CONFIRMED
    db.add(r)
    db.commit()
    db.refresh(r)

    _send_confirmation_email(db, r)
    return _reservation_to_out(r)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation_admin(reservation_id: str, payload: CancelReservation, db: Session = Depends(get_db)):
    if not reservation_id.startswith("resv_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(reservation_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    r = db.execute(select(Reservation).where(Reservation.id == db_id)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Not found")

    if r.status in [ReservationStatus.CANCELLED, ReservationStatus.REJECTED]:
        raise HTTPException(status_code=409, detail="Reservation cannot be cancelled")

    r.status = ReservationStatus.CANCELLED
    db.add(r)
    db.commit()
    db.refresh(r)

    if r.customer_email:
        base_url = None
        try:
            cfg = db.get(AppConfig, "url-hone")
            if cfg and cfg.value and cfg.value.strip():
                base_url = cfg.value.strip().rstrip("/")
        except Exception:
            base_url = None
        manage_path = f"/reservas/{reservation_public_id(r.id)}"
        manage_url = f"{base_url}{manage_path}" if base_url else manage_path

        ctx = {
            "reservation_id": reservation_public_id(r.id),
            "date": r.date,
            "time": r.time,
            "party_size": r.party_size,
            "customer_name": r.customer_name,
            "manage_url": manage_url,
            "cancel_reason": (payload.reason or "").strip() or None,
        }
        send_templated_email_async(
            to=r.customer_email,
            subject=f"Reserva cancelada {ctx['reservation_id']}",
            template_base="reservation_cancelled_customer",
            context=ctx,
        )
    return _reservation_to_out(r)


@router.get("/contacts/projects", response_model=ProjectContactAdminListResponse)
def list_project_requests(limit: int = 100, offset: int = 0, db: Session = Depends(get_db)):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="Invalid limit")
    if offset < 0:
        raise HTTPException(status_code=400, detail="Invalid offset")

    stmt = select(ProjectContact).order_by(ProjectContact.created_at.desc()).offset(offset).limit(limit)
    items = db.execute(stmt).scalars().all()

    return ProjectContactAdminListResponse(
        items=[
            ProjectContactAdminItem(
                id=f"lead_{it.id}",
                name=it.name,
                email=it.email,
                phone=it.phone,
                company=it.company,
                subject=it.subject,
                message=it.message,
                consent=it.consent,
                source=it.source,
                proposalTitle=it.proposal_title,
                proposalDiscipline=it.proposal_discipline,
                proposalDescription=it.proposal_description,
                proposalBio=it.proposal_bio,
                proposalSocials=it.proposal_socials,
                proposalHasFile=bool(it.proposal_has_file or it.proposal_file_base64),
                isRead=it.is_read,
                readAt=it.read_at,
                createdAt=it.created_at,
            )
            for it in items
        ]
    )


def _lead_or_404(db: Session, lead_id: str) -> ProjectContact:
    if not lead_id.startswith("lead_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(lead_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")
    lead = db.execute(select(ProjectContact).where(ProjectContact.id == db_id)).scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Not found")
    return lead


@router.get("/contacts/projects/{lead_id}/file")
def download_project_file(lead_id: str, db: Session = Depends(get_db)):
    """Arquivo adxunto dunha proposta (gárdase en base64; a lista xa non o leva para non pesar MB)."""
    lead = _lead_or_404(db, lead_id)
    raw_b64 = lead.proposal_file_base64 or ""
    if not raw_b64:
        raise HTTPException(status_code=404, detail="Sen arquivo")
    declared, _, payload = raw_b64.partition(",") if raw_b64.startswith("data:") else ("", "", raw_b64)
    try:
        data = base64.b64decode(payload, validate=False)
    except Exception:
        raise HTTPException(status_code=422, detail="Arquivo non válido")
    if data.startswith(b"%PDF-"):
        mime, ext = "application/pdf", "pdf"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime, ext = "image/png", "png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime, ext = "image/jpeg", "jpg"
    else:
        mime, ext = "application/octet-stream", "bin"  # nunca se serve como HTML
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="proposta_{lead.id}.{ext}"', "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/contacts/projects/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_request(lead_id: str, db: Session = Depends(get_db)):
    lead = _lead_or_404(db, lead_id)
    db.delete(lead)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/contacts/projects/stats", response_model=ProjectContactAdminStatsResponse)
def project_requests_stats(db: Session = Depends(get_db)):
    total = db.execute(select(func.count(ProjectContact.id))).scalar_one()
    unread = db.execute(select(func.count(ProjectContact.id)).where(ProjectContact.is_read == False)).scalar_one()  # noqa: E712
    return ProjectContactAdminStatsResponse(total=int(total), unread=int(unread))


@router.post("/contacts/projects/{lead_id}/read")
def mark_project_request_read(lead_id: str, db: Session = Depends(get_db)):
    if not lead_id.startswith("lead_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(lead_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    lead = db.execute(select(ProjectContact).where(ProjectContact.id == db_id)).scalar_one_or_none()
    if not lead:
        raise HTTPException(status_code=404, detail="Not found")

    if not lead.is_read:
        lead.is_read = True
        lead.read_at = datetime.utcnow()
        db.add(lead)
        db.commit()

    return {"id": f"lead_{lead.id}", "isRead": lead.is_read}


@router.post("/contacts/projects/{lead_id}/unread")
def mark_project_request_unread(lead_id: str, db: Session = Depends(get_db)):
    lead = _lead_or_404(db, lead_id)
    if lead.is_read:
        lead.is_read = False
        lead.read_at = None
        db.add(lead)
        db.commit()
    return {"id": f"lead_{lead.id}", "isRead": lead.is_read}


@router.get("/events", response_model=EventAdminListResponse)
def list_events(
    status: str = "all",
    from_: str | None = None,
    to: str | None = None,
    category: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
    db: Session = Depends(get_db),
):
    if status not in {"published", "draft", "all"}:
        raise HTTPException(status_code=400, detail="Invalid status")
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=400, detail="Invalid limit")

    offset = 0
    if cursor:
        try:
            offset = int(cursor)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid cursor")
        if offset < 0:
            raise HTTPException(status_code=400, detail="Invalid cursor")

    stmt = select(Event)
    if status == "published":
        stmt = stmt.where(Event.is_published == True)  # noqa: E712
    elif status == "draft":
        stmt = stmt.where(Event.is_published == False)  # noqa: E712

    if category:
        stmt = stmt.where(Event.category == category)

    if from_:
        try:
            from_dt = datetime.strptime(from_, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid from")
        stmt = stmt.where(Event.date_start >= from_dt)
    else:
        # By default, exclude past events
        stmt = stmt.where(Event.date_start >= datetime.utcnow())

    if to:
        try:
            to_dt = datetime.strptime(to, "%Y-%m-%d") + timedelta(days=1)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid to")
        stmt = stmt.where(Event.date_start < to_dt)

    stmt = stmt.order_by(Event.date_start.asc()).offset(offset).limit(limit + 1)
    rows = db.execute(stmt).scalars().all()

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = str(offset + limit)

    return EventAdminListResponse(
        items=[
            EventAdminListItem(
                id=event_public_id(it.id),
                title=it.title,
                dateStart=it.date_start,
                dateEnd=it.date_end,
                timezone=it.timezone,
                description=it.description,
                category=it.category,
                imageUrl=it.image_url or None,
                locationName=it.location_name,
                isPublished=it.is_published,
                createdAt=it.created_at,
                updatedAt=it.updated_at,
            )
            for it in rows
        ],
        nextCursor=next_cursor,
    )


def _event_image(db: Session, url: str | None, current: str | None = None) -> str:
    """Imaxe do evento: sempre unha URL (foto da galería/interna ou externa), nunca base64.
    A ruta pública /events/evt_N/image non se garda (é só un alias): conserva a imaxe actual."""
    url = (url or "").strip()
    if is_event_proxy_url(url):
        return current or ""
    return _image_or_400(db, url) or ""


@router.post("/events", response_model=EventCreateResponse, status_code=status.HTTP_201_CREATED)
def create_event(payload: EventCreate, db: Session = Depends(get_db)):
    ev = Event(
        title=payload.title,
        date_start=payload.dateStart,
        date_end=payload.dateEnd,
        timezone=payload.timezone,
        description=payload.description,
        category=payload.category,
        image_url=_event_image(db, payload.imageUrl),
        location_name=payload.locationName,
        is_published=payload.isPublished,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return EventCreateResponse(id=event_public_id(ev.id))


@router.put("/events/{event_id}")
def update_event(event_id: str, payload: EventUpdate, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    ev = db.execute(select(Event).where(Event.id == db_id)).scalar_one_or_none()
    if not ev:
        raise HTTPException(status_code=404, detail="Not found")

    ev.title = payload.title
    ev.date_start = payload.dateStart
    ev.date_end = payload.dateEnd
    ev.timezone = payload.timezone
    ev.description = payload.description
    ev.category = payload.category
    old_event_url = ev.image_url
    ev.image_url = _event_image(db, payload.imageUrl, ev.image_url)
    ev.location_name = payload.locationName
    ev.is_published = payload.isPublished

    db.add(ev)
    db.flush()
    if old_event_url != ev.image_url:
        release_menu_image(db, old_event_url, ignore_event_id=ev.id)
    db.commit()
    return {"status": "updated"}


@router.post("/events/{event_id}/publish")
def publish_event(event_id: str, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    ev = db.execute(select(Event).where(Event.id == db_id)).scalar_one_or_none()
    if not ev:
        raise HTTPException(status_code=404, detail="Not found")

    ev.is_published = True
    db.add(ev)
    db.commit()
    return {"id": event_public_id(ev.id), "isPublished": ev.is_published}


@router.post("/events/{event_id}/unpublish")
def unpublish_event(event_id: str, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    ev = db.execute(select(Event).where(Event.id == db_id)).scalar_one_or_none()
    if not ev:
        raise HTTPException(status_code=404, detail="Not found")

    ev.is_published = False
    db.add(ev)
    db.commit()
    return {"id": event_public_id(ev.id), "isPublished": ev.is_published}


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(event_id: str, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    ev = db.execute(select(Event).where(Event.id == db_id)).scalar_one_or_none()
    if not ev:
        raise HTTPException(status_code=404, detail="Not found")

    old_event_url = ev.image_url
    db.delete(ev)
    db.flush()
    release_menu_image(db, old_event_url)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ─── Customers ────────────────────────────────────────────────────────────────


@router.get("/customers", response_model=list[CustomerOut])
def list_customers(
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="Invalid limit")
    if offset < 0:
        raise HTTPException(status_code=400, detail="Invalid offset")

    rows = (
        db.execute(
            select(Customer)
            .order_by(Customer.updated_at.desc())
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [
        CustomerOut(
            id=c.id,
            name=c.name,
            phone=c.phone,
            email=c.email,
            reservationCount=c.reservation_count,
            createdAt=c.created_at,
            updatedAt=c.updated_at,
        )
        for c in rows
    ]
