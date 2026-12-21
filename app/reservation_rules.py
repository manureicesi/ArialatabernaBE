"""Regras das reservas, editables desde o CRM (gárdanse na táboa app_config).

Se unha clave non existe ou ten un valor inválido, úsase o valor por defecto (o de `reservation_slot_capacity`
do entorno para o máximo de reservas por slot), así que o comportamento anterior non cambia ata que se edite.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppConfig
from app.settings import settings

K_MAX_PER_SLOT = "reservas-max-por-slot"
K_MIN_PARTY = "reservas-min-persoas"
K_MAX_PARTY = "reservas-max-persoas"
K_MAX_PEOPLE_SLOT = "reservas-max-persoas-slot"
K_SLOT_MINUTES = "reservas-duracion-slot"
K_NOTICE_HOURS = "reservas-antelacion-horas"
K_MAX_DAYS = "reservas-dias-max"

SLOT_MINUTES_ALLOWED = (10, 15, 20, 30, 45, 60, 90, 120)


def defaults() -> dict[str, str]:
    return {
        K_MAX_PER_SLOT: str(max(1, settings.reservation_slot_capacity)),
        K_MIN_PARTY: "1",
        K_MAX_PARTY: "6",
        K_MAX_PEOPLE_SLOT: "0",
        K_SLOT_MINUTES: "30",
        K_NOTICE_HOURS: "0",
        K_MAX_DAYS: "0",
    }


# clave -> (mínimo, máximo)
_RANGES = {
    K_MAX_PER_SLOT: (1, 100),
    K_MIN_PARTY: (1, 50),
    K_MAX_PARTY: (1, 100),
    K_MAX_PEOPLE_SLOT: (0, 1000),
    K_NOTICE_HOURS: (0, 168),
    K_MAX_DAYS: (0, 365),
}

RULE_KEYS = tuple(defaults().keys())


@dataclass(frozen=True)
class Rules:
    max_per_slot: int
    min_party: int
    max_party: int
    max_people_per_slot: int  # 0 = sen límite
    slot_minutes: int
    notice_hours: int  # 0 = sen antelación mínima
    max_days_ahead: int  # 0 = sen límite


def _as_int(raw: str | None) -> int | None:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def validate_rule(key: str, raw: str) -> str:
    """Devolve o valor normalizado ou lanza ValueError cunha mensaxe en galego."""
    n = _as_int(raw)
    if n is None:
        raise ValueError("Debe ser un número enteiro")
    if key == K_SLOT_MINUTES:
        if n not in SLOT_MINUTES_ALLOWED:
            raise ValueError("A duración do slot debe ser unha de: " + ", ".join(map(str, SLOT_MINUTES_ALLOWED)) + " minutos")
        return str(n)
    lo, hi = _RANGES[key]
    if not lo <= n <= hi:
        raise ValueError(f"Debe estar entre {lo} e {hi}")
    return str(n)


def check_consistency(values: dict[str, str]) -> None:
    mn, mx = _as_int(values.get(K_MIN_PARTY)), _as_int(values.get(K_MAX_PARTY))
    if mn is not None and mx is not None and mn > mx:
        raise ValueError("O mínimo de persoas non pode ser maior que o máximo")


def load_rules(db: Session) -> Rules:
    stored = {k: v for k, v in db.execute(select(AppConfig.key, AppConfig.value).where(AppConfig.key.in_(RULE_KEYS))).all()}
    values = defaults()
    for key in RULE_KEYS:
        if key in stored and stored[key] not in (None, ""):
            try:
                values[key] = validate_rule(key, stored[key])
            except ValueError:
                pass  # valor estragado: queda o por defecto
    if int(values[K_MIN_PARTY]) > int(values[K_MAX_PARTY]):
        values[K_MIN_PARTY], values[K_MAX_PARTY] = defaults()[K_MIN_PARTY], defaults()[K_MAX_PARTY]
    return Rules(
        max_per_slot=int(values[K_MAX_PER_SLOT]),
        min_party=int(values[K_MIN_PARTY]),
        max_party=int(values[K_MAX_PARTY]),
        max_people_per_slot=int(values[K_MAX_PEOPLE_SLOT]),
        slot_minutes=int(values[K_SLOT_MINUTES]),
        notice_hours=int(values[K_NOTICE_HOURS]),
        max_days_ahead=int(values[K_MAX_DAYS]),
    )
