from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import base64
import logging
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import MenuItem, MenuItemType, ScheduleDay, ServiceWindow, Reservation, ReservationStatus, ProjectContact, Event, AppConfig, MenuCategory, MenuCategoryI18n, Customer
from app.schemas import (
    MenuResponse,
    FoodItem,
    WineItem,
    EventPublicDetail,
    EventPublicItem,
    EventPublicListItem,
    EventPublicListResponse,
    ScheduleResponse,
    ScheduleDaySchema,
    ServiceWindowSchema,
    AvailabilityResponse,
    AvailabilitySlot,
    AvailabilityRangeResponse,
    ReservationCreate,
    ReservationOut,
    ReservationCustomer,
    CancelReservation,
    ContactProjectsCreate,
    ContactProjectsOut,
    ConfigItem,
    ConfigListResponse,
    MenuCategoryItem,
)
from app.settings import settings
from app.reservation_rules import load_rules
from app.utils import cents_to_eur, food_public_id, wine_public_id, reservation_public_id, lead_public_id, event_public_id, now_utc
from app.mailer import send_templated_email_async


_logger = logging.getLogger(__name__)


router = APIRouter(prefix="/api/v1")


@router.get("/events", response_model=EventPublicListResponse)
def list_events(
    from_: str | None = None,
    to: str | None = None,
    category: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
    db: Session = Depends(get_db),
):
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

    now = datetime.utcnow()
    max_date = now + timedelta(days=120)

    stmt = select(Event).where(
        Event.is_published == True,  # noqa: E712
        Event.date_start >= now,
        Event.date_start < max_date,
    )
    if category:
        stmt = stmt.where(Event.category == category)

    if from_:
        try:
            from_dt = datetime.strptime(from_, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid from")
        stmt = stmt.where(Event.date_start >= from_dt)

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

    return EventPublicListResponse(
        items=[
            EventPublicListItem(
                id=event_public_id(it.id),
                title=it.title,
                dateStart=it.date_start,
                dateEnd=it.date_end,
                timezone=it.timezone,
                description=it.description,
                category=it.category,
                locationName=it.location_name,
                isPublished=it.is_published,
            )
            for it in rows
        ],
        nextCursor=next_cursor,
    )


@router.get("/events/{event_id}/image")
def get_event_image(event_id: str, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")

    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    it = db.execute(select(Event).where(Event.id == db_id, Event.is_published == True)).scalar_one_or_none()  # noqa: E712
    if not it:
        raise HTTPException(status_code=404, detail="Not found")

    url = (it.image_url or "").strip()
    if not url:
        raise HTTPException(status_code=404, detail="No image available")

    # Imaxe da galería (ou outra ruta propia): redirección á ruta de ficheiro.
    if url.startswith("/api/v1/events/"):
        raise HTTPException(status_code=404, detail="No image available")  # evita bucles co propio alias
    if url.startswith("/") and not url.startswith("//"):
        return RedirectResponse(url, status_code=307)

    # Imaxe antiga gardada como data URL (base64).
    if url.startswith("data:"):
        try:
            header, _, payload = url.partition(",")
            media_type = header[5:].split(";")[0] or "image/jpeg"
            if not media_type.startswith("image/"):
                raise ValueError("not an image")
            data = base64.b64decode(payload) if ";base64" in header else urllib.parse.unquote_to_bytes(payload)
        except Exception:
            raise HTTPException(status_code=404, detail="Invalid image")
        return Response(content=data, media_type=media_type, headers={"Cache-Control": "public, max-age=300"})

    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=404, detail="Invalid image")

    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            image_data = response.read(10 * 1024 * 1024 + 1)
            content_type = response.headers.get("Content-Type", "image/jpeg")
    except Exception:
        logging.getLogger(__name__).warning("Could not fetch image for event %s", event_id, exc_info=True)
        raise HTTPException(status_code=502, detail="Failed to fetch image from URL")
    if len(image_data) > 10 * 1024 * 1024 or not content_type.lower().startswith("image/"):
        raise HTTPException(status_code=502, detail="Invalid image from URL")
    return Response(content=image_data, media_type=content_type, headers={"Cache-Control": "public, max-age=300"})


@router.get("/events/{event_id}", response_model=EventPublicDetail)
def get_event(event_id: str, db: Session = Depends(get_db)):
    if not event_id.startswith("evt_"):
        raise HTTPException(status_code=404, detail="Not found")

    try:
        db_id = int(event_id.split("_", 1)[1])
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    it = db.execute(select(Event).where(Event.id == db_id, Event.is_published == True)).scalar_one_or_none()  # noqa: E712
    if not it:
        raise HTTPException(status_code=404, detail="Not found")

    return EventPublicDetail(
        id=event_public_id(it.id),
        title=it.title,
        dateStart=it.date_start,
        dateEnd=it.date_end,
        timezone=it.timezone,
        description=it.description,
        category=it.category,
        imageUrl=it.image_url,
        locationName=it.location_name,
        isPublished=it.is_published,
        createdAt=it.created_at,
        updatedAt=it.updated_at,
    )


@router.get("/menu", response_model=MenuResponse)
def get_menu(category: str | None = None, subcategory: str | None = None, db: Session = Depends(get_db)):
    stmt = select(MenuItem).where(MenuItem.is_active == True)  # noqa: E712
    if category:
        if category.lower() == "food":
            stmt = stmt.where(MenuItem.type == MenuItemType.FOOD)
        elif category.lower() == "wine":
            stmt = stmt.where(MenuItem.type == MenuItemType.WINE)
    if subcategory:
        stmt = stmt.where(MenuItem.category == subcategory)

    items = db.execute(stmt).scalars().all()

    food: list[FoodItem] = []
    wines: list[WineItem] = []
    updated_at = now_utc()

    for it in items:
        if it.updated_at and it.updated_at > updated_at:
            updated_at = it.updated_at

        if it.type == MenuItemType.FOOD:
            food.append(
                FoodItem(
                    id=food_public_id(it.id),
                    name=it.name,
                    description=it.description,
                    category=it.category,
                    price=cents_to_eur(it.price_cents),
                    tags=[],
                    imageUrl=it.image_url,
                    isActive=it.is_active,
                )
            )
        else:
            wines.append(
                WineItem(
                    id=wine_public_id(it.id),
                    name=it.name,
                    description=it.description,
                    category=it.category,
                    region=it.region,
                    wineType=it.wine_type,
                    grapes=it.grapes,
                    glassPrice=cents_to_eur(it.glass_price_cents),
                    bottlePrice=cents_to_eur(it.bottle_price_cents),
                    imageUrl=it.image_url,
                    isActive=it.is_active,
                )
            )

    return MenuResponse(id="menu_current", updatedAt=updated_at, food=food, wines=wines)


@router.get("/menu/categories", response_model=list[MenuCategoryItem])
def get_menu_categories(category: str | None = None, db: Session = Depends(get_db)):
    stmt = select(MenuCategory).order_by(MenuCategory.orden.asc(), MenuCategory.id.asc())
    if category:
        stmt = stmt.where(MenuCategory.category == category)

    rows = db.execute(stmt).scalars().all()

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
                    MenuCategoryItem(id=k.id, category=k.category, subcategory=k.subcategory, orden=k.orden, nameEs=_i18n.get(k.id, (None, None))[0], nameEn=_i18n.get(k.id, (None, None))[1], children=[])
                    for k in kids
                ],
            )
        )

    return out


@router.get("/menu/food", response_model=list[FoodItem])
def get_food(db: Session = Depends(get_db)):
    items = db.execute(
        select(MenuItem).where(MenuItem.type == MenuItemType.FOOD, MenuItem.is_active == True)  # noqa: E712
    ).scalars().all()

    return [
        FoodItem(
            id=food_public_id(it.id),
            name=it.name,
            description=it.description,
            category=it.category,
            price=cents_to_eur(it.price_cents),
            tags=[],
            imageUrl=it.image_url,
            isActive=it.is_active,
        )
        for it in items
    ]


@router.get("/menu/wines", response_model=list[WineItem])
def get_wines(db: Session = Depends(get_db)):
    items = db.execute(
        select(MenuItem).where(MenuItem.type == MenuItemType.WINE, MenuItem.is_active == True)  # noqa: E712
    ).scalars().all()

    return [
        WineItem(
            id=wine_public_id(it.id),
            name=it.name,
            description=it.description,
            category=it.category,
            region=it.region,
            wineType=it.wine_type,
            grapes=it.grapes,
            glassPrice=cents_to_eur(it.glass_price_cents),
            bottlePrice=cents_to_eur(it.bottle_price_cents),
            imageUrl=it.image_url,
            isActive=it.is_active,
        )
        for it in items
    ]


@router.get("/schedule", response_model=ScheduleResponse)
def get_schedule(from_: str | None = None, to: str | None = None, db: Session = Depends(get_db)):
    stmt = select(ScheduleDay).order_by(ScheduleDay.date.asc())
    if from_:
        stmt = stmt.where(ScheduleDay.date >= from_)
    if to:
        stmt = stmt.where(ScheduleDay.date <= to)

    days = db.execute(stmt).scalars().all()

    out_days: list[ScheduleDaySchema] = []
    for day in days:
        out_days.append(
            ScheduleDaySchema(
                date=day.date,
                open=day.open,
                note=day.note,
                serviceWindows=[ServiceWindowSchema(start=w.start, end=w.end) for w in day.windows],
            )
        )

    return ScheduleResponse(days=out_days)


def _generate_slots(windows: list[ServiceWindow], step_minutes: int = 30) -> list[str]:
    step_minutes = max(5, step_minutes)
    slots: list[str] = []
    for w in windows:
        start_dt = datetime.strptime(w.start, "%H:%M")
        end_dt = datetime.strptime(w.end, "%H:%M")

        current = start_dt
        while current < end_dt:
            slots.append(current.strftime("%H:%M"))
            current = current + timedelta(minutes=step_minutes)

    return sorted(set(slots))


@router.get("/availability", response_model=AvailabilityResponse | AvailabilityRangeResponse)
def get_availability(
    partySize: int,
    date: str | None = None,
    limitDays: int = 7,
    db: Session = Depends(get_db),
):
    rules = load_rules(db)

    def _normalize_date(v: str) -> str:
        if len(v) == 10 and v[2] == "-" and v[5] == "-":
            return datetime.strptime(v, "%d-%m-%Y").strftime("%Y-%m-%d")
        return datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d")

    def _availability_for_day(day_date: str, day: ScheduleDay | None) -> AvailabilityResponse:
        if not day or not day.open:
            return AvailabilityResponse(date=day_date, partySize=partySize, slots=[])

        now_local = datetime.now(ZoneInfo("Europe/Madrid"))
        today = now_local.strftime("%Y-%m-%d")
        if rules.max_days_ahead and day_date > (now_local + timedelta(days=rules.max_days_ahead)).strftime("%Y-%m-%d"):
            return AvailabilityResponse(date=day_date, partySize=partySize, slots=[])
        slot_times = _generate_slots(day.windows, rules.slot_minutes)
        if rules.notice_hours:
            earliest = (now_local + timedelta(hours=rules.notice_hours)).replace(tzinfo=None)
            slot_times = [t for t in slot_times if datetime.strptime(f"{day_date} {t}", "%Y-%m-%d %H:%M") >= earliest]
        is_today = day_date == today
        now_time = now_local.strftime("%H:%M") if is_today else None

        started_windows: list[ServiceWindow] = []
        if is_today:
            started_windows = [w for w in day.windows if now_time >= w.start]

        def _in_started_window(t: str) -> bool:
            return any(w.start <= t < w.end for w in started_windows)

        if is_today:
            slot_times = [t for t in slot_times if t >= now_time]

        res_counts = dict(
            db.execute(
                select(Reservation.time, func.count(Reservation.id))
                .where(
                    Reservation.date == day_date,
                    Reservation.status.in_([ReservationStatus.PENDING, ReservationStatus.CONFIRMED]),
                )
                .group_by(Reservation.time)
            ).all()
        )
        people_counts = dict(
            db.execute(
                select(Reservation.time, func.coalesce(func.sum(Reservation.party_size), 0))
                .where(
                    Reservation.date == day_date,
                    Reservation.status.in_([ReservationStatus.PENDING, ReservationStatus.CONFIRMED]),
                )
                .group_by(Reservation.time)
            ).all()
        )
        capacity = rules.max_per_slot
        party_ok = partySize <= 0 or rules.min_party <= partySize <= rules.max_party
        slots: list[AvailabilitySlot] = []
        for t in slot_times:
            if _in_started_window(t):
                slots.append(AvailabilitySlot(time=t, available=False, reason="Non se pode realizar a reserva automática porque o servizo xa comezou. Por favor, contacte por teléfono."))
            else:
                count = int(res_counts.get(t, 0))
                people = int(people_counts.get(t, 0))
                if not party_ok:
                    slots.append(AvailabilitySlot(time=t, available=False, reason="PARTY_SIZE"))
                    continue
                available = count < capacity and not (rules.max_people_per_slot and people + max(partySize, 0) > rules.max_people_per_slot)
                slots.append(AvailabilitySlot(time=t, available=available, reason=None if available else "FULL"))
        return AvailabilityResponse(date=day_date, partySize=partySize, slots=slots)

    if date is not None:
        try:
            norm = _normalize_date(date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date")

        day = db.execute(select(ScheduleDay).where(ScheduleDay.date == norm)).scalar_one_or_none()
        return _availability_for_day(norm, day)

    if limitDays < 1 or limitDays > 60:
        raise HTTPException(status_code=400, detail="Invalid limitDays")

    from_date = datetime.utcnow().strftime("%Y-%m-%d")
    to_date = (datetime.utcnow() + timedelta(days=limitDays - 1)).strftime("%Y-%m-%d")

    days = (
        db.execute(
            select(ScheduleDay)
            .where(ScheduleDay.date >= from_date, ScheduleDay.date <= to_date)
            .order_by(ScheduleDay.date.asc())
        )
        .scalars()
        .all()
    )
    day_by_date: dict[str, ScheduleDay] = {d.date: d for d in days}

    out_days: list[AvailabilityResponse] = []
    for i in range(limitDays):
        d = (datetime.utcnow() + timedelta(days=i)).strftime("%Y-%m-%d")
        out_days.append(_availability_for_day(d, day_by_date.get(d)))

    return AvailabilityRangeResponse(fromDate=from_date, toDate=to_date, partySize=partySize, days=out_days)


def upsert_customer(db: Session, r: Reservation) -> None:
    """Crea ou actualiza a ficha do cliente a partir dunha reserva (e fai commit)."""
    existing_customer = db.execute(
        select(Customer).where(func.lower(Customer.name) == r.customer_name.strip().lower())
    ).scalar_one_or_none()
    if existing_customer:
        if r.customer_phone:
            existing_customer.phone = r.customer_phone
        if r.customer_email:
            existing_customer.email = r.customer_email
        existing_customer.reservation_count = existing_customer.reservation_count + 1
        db.add(existing_customer)
    else:
        db.add(Customer(name=r.customer_name.strip(), phone=r.customer_phone, email=r.customer_email))
    db.commit()


@router.post("/reservations", response_model=ReservationOut, status_code=status.HTTP_201_CREATED)
def create_reservation(payload: ReservationCreate, db: Session = Depends(get_db)):
    day = db.execute(select(ScheduleDay).where(ScheduleDay.date == payload.date)).scalar_one_or_none()
    if not day or not day.open:
        raise HTTPException(status_code=400, detail="Date is not available")

    within_window = any(w.start <= payload.time < w.end for w in day.windows)
    if not within_window:
        raise HTTPException(status_code=400, detail="Time is not within service hours")

    rules = load_rules(db)
    if not rules.min_party <= payload.partySize <= rules.max_party:
        raise HTTPException(status_code=400, detail=f"Party size must be between {rules.min_party} and {rules.max_party}")
    now_local = datetime.now(ZoneInfo("Europe/Madrid"))
    if rules.max_days_ahead and payload.date > (now_local + timedelta(days=rules.max_days_ahead)).strftime("%Y-%m-%d"):
        raise HTTPException(status_code=400, detail="Date is too far ahead")
    if rules.notice_hours:
        slot_dt = datetime.strptime(f"{payload.date} {payload.time}", "%Y-%m-%d %H:%M")
        if slot_dt < (now_local + timedelta(hours=rules.notice_hours)).replace(tzinfo=None):
            raise HTTPException(status_code=400, detail="Not enough notice for this time")

    count = db.execute(
        select(func.count(Reservation.id)).where(
            Reservation.date == payload.date,
            Reservation.time == payload.time,
            Reservation.status.in_([ReservationStatus.PENDING, ReservationStatus.CONFIRMED]),
        )
    ).scalar_one()

    if int(count) >= rules.max_per_slot:
        raise HTTPException(status_code=409, detail="Slot is full")
    if rules.max_people_per_slot:
        people = db.execute(
            select(func.coalesce(func.sum(Reservation.party_size), 0)).where(
                Reservation.date == payload.date,
                Reservation.time == payload.time,
                Reservation.status.in_([ReservationStatus.PENDING, ReservationStatus.CONFIRMED]),
            )
        ).scalar_one()
        if int(people) + payload.partySize > rules.max_people_per_slot:
            raise HTTPException(status_code=409, detail="Slot is full")

    r = Reservation(
        date=payload.date,
        time=payload.time,
        party_size=payload.partySize,
        customer_name=payload.customer.name,
        customer_phone=payload.customer.phone,
        customer_email=str(payload.customer.email) if payload.customer.email else None,
        notes=payload.notes,
        status=ReservationStatus.PENDING,
    )
    db.add(r)
    db.commit()
    db.refresh(r)

    upsert_customer(db, r)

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
        "customer_phone": r.customer_phone,
        "customer_email": r.customer_email,
        "notes": r.notes,
        "manage_url": manage_url,
    }
    if settings.admin_email:
        send_templated_email_async(
            to=settings.admin_email,
            subject=f"Nova reserva {ctx['reservation_id']}",
            template_base="reservation_admin",
            context=ctx,
        )

    if r.customer_email:
        send_templated_email_async(
            to=r.customer_email,
            subject=f"Reserva recibida {ctx['reservation_id']}",
            template_base="reservation_customer",
            context=ctx,
        )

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


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: str, db: Session = Depends(get_db)):
    if not reservation_id.startswith("resv_"):
        raise HTTPException(status_code=404, detail="Not found")
    db_id = int(reservation_id.split("_", 1)[1])

    r = db.execute(select(Reservation).where(Reservation.id == db_id)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Not found")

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


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(reservation_id: str, payload: CancelReservation, db: Session = Depends(get_db)):
    if not reservation_id.startswith("resv_"):
        raise HTTPException(status_code=404, detail="Not found")
    db_id = int(reservation_id.split("_", 1)[1])

    r = db.execute(select(Reservation).where(Reservation.id == db_id)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Not found")

    if r.status in [ReservationStatus.CANCELLED, ReservationStatus.REJECTED]:
        raise HTTPException(status_code=409, detail="Reservation cannot be cancelled")

    r.status = ReservationStatus.CANCELLED
    db.add(r)
    db.commit()
    db.refresh(r)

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
        "customer_phone": r.customer_phone,
        "customer_email": r.customer_email,
        "notes": r.notes,
        "manage_url": manage_url,
        "cancel_reason": (payload.reason or "").strip() or None,
    }

    if settings.admin_email:
        send_templated_email_async(
            to=settings.admin_email,
            subject=f"Reserva cancelada {ctx['reservation_id']}",
            template_base="reservation_cancelled_admin",
            context=ctx,
        )

    if r.customer_email:
        send_templated_email_async(
            to=r.customer_email,
            subject=f"Reserva cancelada {ctx['reservation_id']}",
            template_base="reservation_cancelled_customer",
            context=ctx,
        )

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


@router.post("/contacts/projects", response_model=ContactProjectsOut, status_code=status.HTTP_202_ACCEPTED)
def contact_projects(payload: ContactProjectsCreate, db: Session = Depends(get_db)):
    if payload.honeypot:
        raise HTTPException(status_code=400, detail="Invalid payload")

    lead = ProjectContact(
        name=payload.name,
        email=str(payload.email),
        phone=payload.phone,
        company=payload.company,
        subject=payload.subject,
        message=payload.message,
        consent=payload.consent,
        source=payload.source,
        proposal_title=payload.proposalTitle,
        proposal_discipline=payload.proposalDiscipline,
        proposal_description=payload.proposalDescription,
        proposal_bio=payload.proposalBio,
        proposal_socials=payload.proposalSocials,
        proposal_has_file=payload.proposalHasFile,
        proposal_file_base64=payload.proposalFileBase64,
    )

    db.add(lead)
    db.commit()
    db.refresh(lead)

    return ContactProjectsOut(id=lead_public_id(lead.id))


@router.get("/config", response_model=list[ConfigItem])
def get_public_config(db: Session = Depends(get_db)):
    items = db.execute(select(AppConfig)).scalars().all()
    return [ConfigItem(key=i.key, value=i.value) for i in items]
