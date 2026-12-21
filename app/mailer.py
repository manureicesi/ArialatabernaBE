from __future__ import annotations

import logging
import smtplib
import threading
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.settings import settings


_logger = logging.getLogger(__name__)


_templates_dir = Path(__file__).resolve().parent / "email_templates"
_env = Environment(
    loader=FileSystemLoader(str(_templates_dir)),
    autoescape=select_autoescape(enabled_extensions=("html", "xml")),
)


_assets_dir = _templates_dir / "assets"
# Imaxes en liña (cid:) dos correos: o logo non depende de que o cliente de correo cargue imaxes externas.
_INLINE_IMAGES = {"logo-icon": "logo-icon.png", "logo-full": "logo-full.png"}

_WEEKDAYS = ["luns", "martes", "mércores", "xoves", "venres", "sábado", "domingo"]
_MONTHS = ["xaneiro", "febreiro", "marzo", "abril", "maio", "xuño", "xullo", "agosto", "setembro", "outubro", "novembro", "decembro"]


def _pretty_date(iso: str) -> str | None:
    try:
        d = datetime.strptime(str(iso), "%Y-%m-%d")
    except ValueError:
        return None
    return f"{_WEEKDAYS[d.weekday()]}, {d.day} de {_MONTHS[d.month - 1]} de {d.year}"


def _site_context() -> dict:
    """Datos do local para o pé dos correos (da config do CRM). Nunca debe fallar o envío por isto."""
    site = {"name": "A Riala Taberna", "address": "", "phone": "", "email": ""}
    try:
        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import AppConfig

        db = SessionLocal()
        try:
            rows = dict(db.execute(select(AppConfig.key, AppConfig.value).where(AppConfig.key.in_(["direccion", "telefono-contacto", "mail-contacto"]))).all())
        finally:
            db.close()
        site["address"] = (rows.get("direccion") or "").strip()
        site["phone"] = (rows.get("telefono-contacto") or "").strip()
        mail = (rows.get("mail-contacto") or "").strip()
        site["email"] = mail if "@" in mail and len(mail) > 3 else ""
    except Exception:
        _logger.debug("Could not load site context for email", exc_info=True)
    return site


def _render_template(name: str, context: dict) -> str:
    tpl = _env.get_template(name)
    return tpl.render(**context)


def _with_defaults(context: dict) -> dict:
    ctx = dict(context)
    ctx.setdefault("site", _site_context())
    if "date" in ctx and "date_pretty" not in ctx:
        ctx["date_pretty"] = _pretty_date(ctx["date"])
    return ctx


def _smtp_configured() -> bool:
    return bool(settings.smtp_host and (settings.mail_from or settings.smtp_user))


def send_templated_email(*, to: str, subject: str, template_base: str, context: dict) -> None:
    if not to:
        return
    if not _smtp_configured():
        _logger.warning("SMTP not configured; skipping email to %s", to)
        return

    from_addr = settings.mail_from or settings.smtp_user
    if not from_addr:
        _logger.warning("MAIL_FROM not configured; skipping email to %s", to)
        return

    txt_name = f"{template_base}.txt"
    html_name = f"{template_base}.html"

    context = _with_defaults(context)
    text_body = _render_template(txt_name, context)
    html_body = None
    try:
        html_body = _render_template(html_name, context)
    except Exception:
        _logger.exception("Could not render HTML email %s; sending text only", html_name)
        html_body = None

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
        html_part = msg.get_body(preferencelist=("html",))
        for cid, filename in _INLINE_IMAGES.items():
            if html_part is not None and f"cid:{cid}" in html_body:
                try:
                    data = (_assets_dir / filename).read_bytes()
                except OSError:
                    continue
                html_part.add_related(data, maintype="image", subtype="png", cid=f"<{cid}>", filename=filename, disposition="inline")

    try:
        if settings.smtp_use_tls and settings.smtp_port == 465:
            smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15)
        else:
            smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
            if settings.smtp_use_tls:
                smtp.starttls()
        with smtp:
            if settings.smtp_user and settings.smtp_password:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except Exception:
        _logger.exception(
            "Failed sending email to %s (smtp_host=%s smtp_port=%s smtp_use_tls=%s smtp_user=%s)",
            to,
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_use_tls,
            settings.smtp_user,
        )
        raise


def send_templated_email_async(*, to: str, subject: str, template_base: str, context: dict) -> None:
    def _runner() -> None:
        try:
            send_templated_email(to=to, subject=subject, template_base=template_base, context=context)
        except Exception:
            _logger.exception("Async email send failed")

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
