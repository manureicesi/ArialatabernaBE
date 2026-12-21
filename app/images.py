"""Validación e procesado das fotos subidas.

Pillow abre o ficheiro de verdade (non nos fiamos do tipo MIME nin da extensión),
corrixe a orientación EXIF, limita o tamaño e xera unha miniatura. O resultado
sempre é JPEG ou PNG (se hai transparencia): nunca se serve o ficheiro orixinal,
así que non hai forma de colar SVG/HTML como se fose unha imaxe.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 80_000_000

MAX_FULL = 2400
MAX_THUMB = 640
ALLOWED_FORMATS = {"JPEG", "MPO", "PNG", "WEBP", "GIF"}


class InvalidImage(ValueError):
    pass


@dataclass
class ProcessedImage:
    data: bytes
    content_type: str
    thumb: bytes
    thumb_content_type: str
    width: int
    height: int


def _encode(img: Image.Image, alpha: bool, quality: int) -> tuple[bytes, str]:
    buf = io.BytesIO()
    if alpha:
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "image/png"
    img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
    return buf.getvalue(), "image/jpeg"


def process_image(raw: bytes) -> ProcessedImage:
    try:
        img = Image.open(io.BytesIO(raw))
        fmt = (img.format or "").upper()
        if fmt not in ALLOWED_FORMATS:
            raise InvalidImage("Formato non soportado. Usa JPG, PNG, WebP ou GIF.")
        img.load()
    except InvalidImage:
        raise
    except Exception as exc:  # Pillow lanza moitos tipos de erro (corrupto, bomba de descompresión...)
        raise InvalidImage("Non se puido ler a imaxe (ficheiro danado ou demasiado grande).") from exc

    img = ImageOps.exif_transpose(img)
    alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if alpha:
        img = img.convert("RGBA")

    full = img.copy()
    full.thumbnail((MAX_FULL, MAX_FULL), Image.Resampling.LANCZOS)
    data, content_type = _encode(full, alpha, 85)

    thumb_img = full.copy()
    thumb_img.thumbnail((MAX_THUMB, MAX_THUMB), Image.Resampling.LANCZOS)
    thumb, thumb_type = _encode(thumb_img, alpha, 80)

    return ProcessedImage(
        data=data,
        content_type=content_type,
        thumb=thumb,
        thumb_content_type=thumb_type,
        width=full.width,
        height=full.height,
    )
