"""Menú da web (orde e nomes por idioma) e etiquetas editables da carta/viños."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.models import MenuCategory, MenuCategoryI18n, MenuItem, MenuItemType, NavItem
from app.schemas import (
    MenuCategoryItem,
    MenuCategoryOrder,
    MenuCategoryUpdate,
    NavItemOut,
    NavUpdate,
)

public_router = APIRouter(prefix="/api/v1")
admin_router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])

# Entradas que existen na web (a clave coincide co id da sección do frontend).
NAV_KEYS = ["home", "events", "gallery", "menu", "reservations", "projects", "careers"]


def seed_nav_items(db: Session) -> None:
    """Crea as entradas que falten, ao final, sen tocar a orde nin os nomes xa configurados."""
    existing = {n.key: n for n in db.execute(select(NavItem)).scalars().all()}
    position = max([n.position for n in existing.values()], default=0)
    changed = False
    for key in NAV_KEYS:
        if key not in existing:
            position += 1
            db.add(NavItem(key=key, position=position))
            changed = True
    if changed:
        db.commit()


def _nav_out(n: NavItem) -> NavItemOut:
    return NavItemOut(key=n.key, visible=bool(n.visible) if n.visible is not None else True, labelGl=n.label_gl, labelEs=n.label_es, labelEn=n.label_en)


def _nav_list(db: Session) -> list[NavItemOut]:
    rows = db.execute(select(NavItem).order_by(NavItem.position.asc(), NavItem.key.asc())).scalars().all()
    return [_nav_out(n) for n in rows if n.key in NAV_KEYS]


@public_router.get("/nav", response_model=list[NavItemOut])
def public_nav(db: Session = Depends(get_db)):
    return _nav_list(db)


@admin_router.get("/nav", response_model=list[NavItemOut])
def admin_nav(db: Session = Depends(get_db)):
    return _nav_list(db)


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


@admin_router.put("/nav", response_model=list[NavItemOut])
def update_nav(payload: NavUpdate, db: Session = Depends(get_db)):
    keys = [i.key for i in payload.items]
    if len(set(keys)) != len(keys) or any(k not in NAV_KEYS for k in keys):
        raise HTTPException(status_code=400, detail="Invalid navigation keys")
    rows = {n.key: n for n in db.execute(select(NavItem)).scalars().all()}
    for pos, item in enumerate(payload.items, start=1):
        row = rows.get(item.key) or NavItem(key=item.key)
        row.position = pos
        row.visible = True if item.key == "home" else item.visible  # o inicio non se pode ocultar
        row.label_gl = _clean(item.labelGl)
        row.label_es = _clean(item.labelEs)
        row.label_en = _clean(item.labelEn)
        db.add(row)
    # Entradas non enviadas: ao final, na súa orde actual.
    tail = len(payload.items)
    for key, row in sorted(rows.items(), key=lambda kv: kv[1].position):
        if key not in keys:
            tail += 1
            row.position = tail
            db.add(row)
    db.commit()
    return _nav_list(db)


# ---------------------------------------------------------------- Etiquetas do menú / viños

_TYPE_BY_PARENT = {"cocina": MenuItemType.FOOD, "comida": MenuItemType.FOOD, "adega": MenuItemType.WINE, "vino": MenuItemType.WINE}


def _parent_type(parent_name: str) -> MenuItemType | None:
    return _TYPE_BY_PARENT.get((parent_name or "").strip().lower())


def _norm(v: str | None) -> str:
    return (v or "").strip().casefold()


def seed_menu_tags(db: Session) -> None:
    """Garante que cada etiqueta que xa usan os pratos/viños existe como categoría editable.

    Nunca debe romper o arranque: compara sen maiúsculas/espazos (como fai a colación de MySQL)
    e, se algo falla, desfai e segue.
    """
    try:
        for parent_name, item_type in (("cocina", MenuItemType.FOOD), ("adega", MenuItemType.WINE)):
            used = {
                c.strip(): None
                for (c,) in db.execute(select(MenuItem.category).where(MenuItem.type == item_type).distinct()).all()
                if c and c.strip() and c.strip() != "Outros"
            }
            if not used:
                continue
            all_rows = db.execute(select(MenuCategory)).scalars().all()
            parent = next(
                (p for p in all_rows if p.parent_id is None and _parent_type(p.category) == item_type),
                None,
            )
            if parent is None:
                parent = MenuCategory(category=parent_name, subcategory=None, orden=0, parent_id=None)
                db.add(parent)
                db.flush()
                all_rows.append(parent)
            # Calquera fila con ese par (categoría, subcategoría) conta como existente, sexa cal for o seu pai.
            known = {(_norm(r.category), _norm(r.subcategory)) for r in all_rows if r.subcategory}
            orden = max([r.orden for r in all_rows if r.parent_id == parent.id], default=0)
            for name in sorted(used):
                if (_norm(parent.category), _norm(name)) in known:
                    continue
                orden += 1
                db.add(MenuCategory(category=parent.category, subcategory=name, orden=orden, parent_id=parent.id))
                known.add((_norm(parent.category), _norm(name)))
        db.commit()
    except Exception:  # noqa: BLE001 - o sementado é un extra; nunca debe impedir que a API arranque
        db.rollback()
        logging.getLogger(__name__).exception("seed_menu_tags failed; skipping")


def _tag_or_404(db: Session, tag_id: int) -> MenuCategory:
    tag = db.get(MenuCategory, tag_id)
    if not tag or tag.parent_id is None:
        raise HTTPException(status_code=404, detail="Not found")
    return tag


def _item_count(db: Session, parent: MenuCategory, name: str) -> int:
    t = _parent_type(parent.category)
    if t is None:
        return 0
    return db.execute(
        select(func.count()).select_from(MenuItem).where(MenuItem.type == t, MenuItem.category == name)
    ).scalar_one()


def _tag_out(db: Session, tag: MenuCategory, parent: MenuCategory) -> MenuCategoryItem:
    tr = db.get(MenuCategoryI18n, tag.id)
    return MenuCategoryItem(
        id=tag.id,
        category=tag.category,
        subcategory=tag.subcategory,
        orden=tag.orden,
        nameEs=tr.name_es if tr else None,
        nameEn=tr.name_en if tr else None,
        itemCount=_item_count(db, parent, tag.subcategory or ""),
    )


@admin_router.put("/menu/categories/order", response_model=list[int])
def reorder_menu_tags(payload: MenuCategoryOrder, db: Session = Depends(get_db)):
    """Reordena as etiquetas dun mesmo grupo (cociña ou adega) segundo a lista de ids."""
    tags = [db.get(MenuCategory, i) for i in payload.ids]
    if any(t is None or t.parent_id is None for t in tags) or len({t.parent_id for t in tags}) != 1 or len(set(payload.ids)) != len(payload.ids):
        raise HTTPException(status_code=400, detail="Invalid tag list")
    for pos, tag in enumerate(tags, start=1):
        tag.orden = pos
        db.add(tag)
    db.commit()
    return payload.ids


@admin_router.put("/menu/categories/{tag_id}", response_model=MenuCategoryItem)
def update_menu_tag(tag_id: int, payload: MenuCategoryUpdate, db: Session = Depends(get_db)):
    tag = _tag_or_404(db, tag_id)
    parent = db.get(MenuCategory, tag.parent_id)
    fields = payload.model_fields_set

    if "subcategory" in fields and payload.subcategory is not None:
        new_name = payload.subcategory.strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="Name required")
        if new_name != tag.subcategory:
            clash = db.execute(
                select(MenuCategory.id).where(MenuCategory.category == tag.category, MenuCategory.subcategory == new_name)
            ).first()
            if clash:
                raise HTTPException(status_code=409, detail="Name already exists")
            t = _parent_type(parent.category)
            if t is not None:
                for it in db.execute(select(MenuItem).where(MenuItem.type == t, MenuItem.category == tag.subcategory)).scalars():
                    it.category = new_name
                    db.add(it)
            tag.subcategory = new_name
            db.add(tag)

    if "nameEs" in fields or "nameEn" in fields:
        tr = db.get(MenuCategoryI18n, tag.id) or MenuCategoryI18n(category_id=tag.id)
        if "nameEs" in fields:
            tr.name_es = _clean(payload.nameEs)
        if "nameEn" in fields:
            tr.name_en = _clean(payload.nameEn)
        db.add(tr)

    db.commit()
    db.refresh(tag)
    return _tag_out(db, tag, parent)


@admin_router.delete("/menu/categories/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_menu_tag(tag_id: int, db: Session = Depends(get_db)):
    tag = db.get(MenuCategory, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Not found")
    if tag.parent_id is None:
        raise HTTPException(status_code=400, detail="Cannot delete parent category")
    parent = db.get(MenuCategory, tag.parent_id)
    if _item_count(db, parent, tag.subcategory or "") > 0:
        raise HTTPException(status_code=409, detail="Category in use")
    tr = db.get(MenuCategoryI18n, tag.id)
    if tr:
        db.delete(tr)
    db.delete(tag)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
