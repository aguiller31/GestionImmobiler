"""Handwritten signature of a user (an image), printed on generated documents.

The upload is flattened on white, cropped to the ink, scaled down and stored as a small JPEG,
which PDF files embed as is (DCTDecode): no image decoding when a document is generated.
"""

from __future__ import annotations

import io
from contextvars import ContextVar
from datetime import datetime

from app.timeutil import utcnow

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlmodel import Session

from app.models import User, UserSignature

MAX_BYTES = 5 * 1024 * 1024
# Printed above the signature image, as one writes it by hand under a document one accepts.
APPROVAL = "Lu et approuvé"

# Whether the documents of the current request carry the signature: a page or a PDF asked with
# ``?signature=0`` leaves it out (middleware.SignatureChoiceMiddleware). Elsewhere it is printed.
_wanted: ContextVar[bool] = ContextVar("signature_wanted", default=True)


def wanted() -> bool:
    return _wanted.get()


def set_wanted(value: bool):
    """Set the choice for the current request; returns the token for ``reset_wanted``."""
    return _wanted.set(value)


def reset_wanted(token) -> None:
    _wanted.reset(token)
MAX_SIZE = (900, 300)


def normalize(raw: bytes) -> tuple[bytes, int, int]:
    """JPEG bytes, width and height. ValueError when the file is not a usable image."""
    if not raw:
        raise ValueError("Choisissez une image de votre signature.")
    if len(raw) > MAX_BYTES:
        raise ValueError("Image trop lourde (5 Mo au plus).")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            source.load()
            image = ImageOps.exif_transpose(source)
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, "white")
                flat.paste(rgba, mask=rgba.getchannel("A"))
                image = flat
            else:
                image = image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Ce fichier n’est pas une image lisible (PNG ou JPEG).") from exc
    # Crop to the ink: what differs from a white background, with a small margin.
    gray = image.convert("L").point(lambda value: 255 if value < 200 else 0)
    box = gray.getbbox()
    if box is None:
        raise ValueError("L’image semble vide : aucune signature détectée.")
    pad = 8
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, image.width), min(box[3] + pad, image.height))
    image = image.crop(box)
    image.thumbnail(MAX_SIZE)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88, optimize=True)
    return out.getvalue(), image.width, image.height


def get(session: Session, user_id: int | None) -> UserSignature | None:
    return session.get(UserSignature, user_id) if user_id else None


def save(session: Session, user_id: int, raw: bytes) -> UserSignature:
    jpeg, width, height = normalize(raw)
    row = session.get(UserSignature, user_id) or UserSignature(user_id=user_id, jpeg=b"", width=1, height=1)
    row.jpeg, row.width, row.height, row.updated_at = jpeg, width, height, utcnow()
    session.add(row)
    _flag(session, user_id, True)
    session.commit()
    return row


def delete(session: Session, user_id: int) -> None:
    row = session.get(UserSignature, user_id)
    if row is not None:
        session.delete(row)
    _flag(session, user_id, False)
    session.commit()


def _flag(session: Session, user_id: int, value: bool) -> None:
    user = session.get(User, user_id)
    if user is not None and user.has_signature != value:
        user.has_signature = value
        session.add(user)


def offered(user) -> bool:
    """Whether to offer « Avec ma signature » to this user (no query: a column of the user)."""
    return bool(getattr(user, "has_signature", False))




def url(user, always: bool = False) -> str | None:
    """Address of the user's signature image for printable pages, or None (also when this
    request asked for no signature, unless ``always``: the settings page shows it)."""
    from sqlalchemy.orm import object_session

    if not always and not wanted():
        return None

    session = object_session(user) if user is not None else None
    row = get(session, user.id) if session is not None else None
    return f"/settings/account/signature.jpg?v={int(row.updated_at.timestamp())}" if row else None


def pdf_lines(user, align: str = "left") -> list:
    """« Lu et approuvé » and the signature image, or nothing (no signature saved, or this
    request asked for none). Looked up through the user's own session."""
    from sqlalchemy.orm import object_session

    from app.services.simple_pdf import Line

    if not wanted():
        return []
    session = object_session(user) if user is not None else None
    row = get(session, user.id) if session is not None else None
    if row is None:
        return []
    return [Line(APPROVAL, align=align, space_before=4),
            Line(image=(row.jpeg, row.width, row.height), image_height=44, align=align, space_before=2)]
