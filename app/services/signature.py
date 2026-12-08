"""Handwritten signature of a user (an image), printed on generated documents.

The upload is flattened on white, cropped to the ink, scaled down and stored as a small JPEG,
which PDF files embed as is (DCTDecode): no image decoding when a document is generated.
"""

from __future__ import annotations

import io
from datetime import datetime

from app.timeutil import utcnow

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlmodel import Session

from app.models import UserSignature

MAX_BYTES = 5 * 1024 * 1024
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
    session.commit()
    return row


def delete(session: Session, user_id: int) -> None:
    row = session.get(UserSignature, user_id)
    if row is not None:
        session.delete(row)
        session.commit()




def url(user) -> str | None:
    """Address of the user's signature image for printable pages, or None."""
    from sqlalchemy.orm import object_session

    session = object_session(user) if user is not None else None
    row = get(session, user.id) if session is not None else None
    return f"/settings/account/signature.jpg?v={int(row.updated_at.timestamp())}" if row else None


def pdf_lines(user, align: str = "left") -> list:
    """The signature as a PDF line, or nothing. Looked up through the user's own session."""
    from sqlalchemy.orm import object_session

    from app.services.simple_pdf import Line

    session = object_session(user) if user is not None else None
    row = get(session, user.id) if session is not None else None
    if row is None:
        return []
    return [Line(image=(row.jpeg, row.width, row.height), image_height=44, align=align, space_before=4)]
