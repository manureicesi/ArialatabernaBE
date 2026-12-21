from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import String, Integer, DateTime, Date, Boolean, Text, Enum, ForeignKey, UniqueConstraint, LargeBinary
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class MenuItemType(str, enum.Enum):
    FOOD = "FOOD"
    WINE = "WINE"


class ReservationStatus(str, enum.Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class MenuItem(Base):
    __tablename__ = "menu_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[MenuItemType] = mapped_column(Enum(MenuItemType), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)

    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    region: Mapped[str | None] = mapped_column(String(100), nullable=True)
    wine_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    grapes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    glass_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bottle_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)

    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MenuCategory(Base):
    __tablename__ = "menu_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    category: Mapped[str] = mapped_column(String(100), index=True)
    subcategory: Mapped[str | None] = mapped_column(String(150), nullable=True)
    orden: Mapped[int] = mapped_column(Integer, default=0, index=True)

    parent_id: Mapped[int | None] = mapped_column(ForeignKey("menu_categories.id"), nullable=True, index=True)
    parent: Mapped[Optional["MenuCategory"]] = relationship(remote_side="MenuCategory.id", back_populates="children")
    children: Mapped[list["MenuCategory"]] = relationship(back_populates="parent", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("category", "subcategory", name="uq_menu_category"),)


class ScheduleDay(Base):
    __tablename__ = "schedule_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(10), index=True, unique=True)  # YYYY-MM-DD
    open: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)

    windows: Mapped[list["ServiceWindow"]] = relationship(back_populates="day", cascade="all, delete-orphan")


class ServiceWindow(Base):
    __tablename__ = "service_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_id: Mapped[int] = mapped_column(ForeignKey("schedule_days.id"), index=True)

    start: Mapped[str] = mapped_column(String(5))  # HH:MM
    end: Mapped[str] = mapped_column(String(5))  # HH:MM

    day: Mapped[ScheduleDay] = relationship(back_populates="windows")

    __table_args__ = (UniqueConstraint("day_id", "start", "end", name="uq_day_window"),)


class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    time: Mapped[str] = mapped_column(String(5), index=True)  # HH:MM
    party_size: Mapped[int] = mapped_column(Integer)

    # Token aleatorio (UUID) para o enlace público de xestión: non se pode adiviñar nin deducir do id.
    public_token: Mapped[str | None] = mapped_column(String(36), unique=True, index=True, nullable=True, default=lambda: str(uuid.uuid4()))

    customer_name: Mapped[str] = mapped_column(String(120))
    customer_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    customer_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[ReservationStatus] = mapped_column(Enum(ReservationStatus), default=ReservationStatus.PENDING, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ProjectContact(Base):
    __tablename__ = "project_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), index=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    company: Mapped[str | None] = mapped_column(String(120), nullable=True)
    subject: Mapped[str] = mapped_column(String(255))
    message: Mapped[str] = mapped_column(Text)
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)

    proposal_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    proposal_discipline: Mapped[str | None] = mapped_column(String(120), nullable=True)
    proposal_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposal_bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposal_socials: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    proposal_has_file: Mapped[bool] = mapped_column(Boolean, default=False)
    proposal_file_base64: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AppConfig(Base):
    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    title: Mapped[str] = mapped_column(String(255), index=True)
    date_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    date_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Madrid")
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(100), index=True)
    image_url: Mapped[str] = mapped_column(Text)
    location_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    is_published: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    reservation_count: Mapped[int] = mapped_column(Integer, default=1)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# LONGBLOB en MySQL (o BLOB normal só chega a 64 KB); noutros motores, o tipo xenérico.
BigBinary = LargeBinary().with_variant(LONGBLOB(), "mysql")


class PhotoFolder(Base):
    __tablename__ = "photo_folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, index=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    # Carpeta que se abre por defecto na galería pública (como moito unha).
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Identificador aleatorio para as URL públicas (non se poden adiviñar polo id).
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("photo_folders.id"), nullable=True, index=True)

    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(50))
    thumb_content_type: Mapped[str] = mapped_column(String(50))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)

    # deferred: as listaxes non cargan os bytes das imaxes.
    data: Mapped[bytes] = mapped_column(BigBinary, deferred=True)
    thumb: Mapped[bytes] = mapped_column(BigBinary, deferred=True)

    is_cover: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    cover_order: Mapped[int] = mapped_column(Integer, default=0)

    # False = imaxe interna (ex. foto dun prato/viño): ten URL propia pero non aparece na galería.
    in_gallery: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # Foto da biblioteca (sae no CRM) que non se amosa na galería pública: icona da web, portadas, etc.
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class EventCategory(Base):
    __tablename__ = "event_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name_es: Mapped[str | None] = mapped_column(String(100), nullable=True)
    name_en: Mapped[str | None] = mapped_column(String(100), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, index=True)


class MenuCategoryI18n(Base):
    """Nome da etiqueta do menú/viños noutros idiomas. O nome base (galego) vive en MenuCategory.subcategory."""

    __tablename__ = "menu_category_i18n"

    category_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name_es: Mapped[str | None] = mapped_column(String(150), nullable=True)
    name_en: Mapped[str | None] = mapped_column(String(150), nullable=True)


class NavItem(Base):
    """Entradas do menú da web: orde e nome mostrable por idioma (null = texto por defecto do idioma)."""

    __tablename__ = "nav_items"

    key: Mapped[str] = mapped_column(String(30), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0, index=True)
    label_gl: Mapped[str | None] = mapped_column(String(60), nullable=True)
    label_es: Mapped[str | None] = mapped_column(String(60), nullable=True)
    label_en: Mapped[str | None] = mapped_column(String(60), nullable=True)
    visible: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")


class PageView(Base):
    """Visita a unha páxina da web pública (analítica propia, sen cookies nin IPs gardadas)."""

    __tablename__ = "page_views"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    day: Mapped[date] = mapped_column(Date, index=True)  # día en hora de Madrid
    path: Mapped[str] = mapped_column(String(255))
    section: Mapped[str] = mapped_column(String(32), index=True)
    visitor: Mapped[str] = mapped_column(String(32), index=True)  # hash diario, non reversible
    referrer: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    device: Mapped[str] = mapped_column(String(16), default="desktop")
    browser: Mapped[str] = mapped_column(String(24), default="other")
    lang: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)


class SiteFile(Base):
    """Ficheiros descargables da web configurables desde o CRM (por exemplo o rider técnico en PDF/PNG)."""

    __tablename__ = "site_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(BigBinary, deferred=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
