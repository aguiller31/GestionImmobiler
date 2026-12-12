"""Files sent together (« Envoi après la signature »): made lighter (scans downscaled and
re-encoded) and packed in one zip. Uses pypdf and Pillow, already required; nothing is stored."""

import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter

MAX_SIDE = 1654   # pixels: an A4 page at 200 dpi, still sharp on screen and on paper
JPEG_QUALITY = 70
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def _flat(picture: Image.Image) -> Image.Image:
    """RGB or grey, transparency on white (JPEG has none)."""
    if picture.mode in ("RGB", "L"):
        return picture
    if picture.mode in ("RGBA", "LA", "P"):
        picture = picture.convert("RGBA")
        background = Image.new("RGB", picture.size, "white")
        background.paste(picture, mask=picture.getchannel("A"))
        return background
    return picture.convert("RGB")


def compress_pdf(raw: bytes, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> bytes:
    """The PDF with its pictures downscaled and re-encoded as JPEG, its streams compressed; the
    original when that is not lighter or the file cannot be read (encrypted, damaged)."""
    try:
        writer = PdfWriter(clone_from=PdfReader(BytesIO(raw)))
        for page in writer.pages:
            for image in page.images:
                try:
                    picture = image.image
                    if picture is None or picture.mode == "1":  # black and white fax scans are already light
                        continue
                    big = max(picture.size) > max_side
                    if not big and (image.name or "").lower().endswith((".jpg", ".jpeg")):
                        continue
                    picture = _flat(picture)
                    if big:
                        picture.thumbnail((max_side, max_side), Image.LANCZOS)
                    image.replace(picture, quality=quality)
                except Exception:  # noqa: BLE001 - an image pypdf cannot rewrite is kept as it is
                    continue
            try:
                page.compress_content_streams()
            except Exception:  # noqa: BLE001
                pass
        writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        out = BytesIO()
        writer.write(out)
        result = out.getvalue()
    except Exception:  # noqa: BLE001 - never block a sending: the file goes as it is
        return raw
    return result if len(result) < len(raw) else raw


def compress_image(name: str, raw: bytes, max_side: int = MAX_SIDE, quality: int = JPEG_QUALITY) -> tuple[str, bytes]:
    """A photo or scan downscaled and saved as JPEG (the name follows); the original if not lighter."""
    try:
        with Image.open(BytesIO(raw)) as source:
            source.load()
            picture = _flat(source)
            picture.thumbnail((max_side, max_side), Image.LANCZOS)
            out = BytesIO()
            picture.save(out, "JPEG", quality=quality, optimize=True)
    except Exception:  # noqa: BLE001
        return name, raw
    if out.tell() >= len(raw):
        return name, raw
    return f"{Path(name).stem}.jpg", out.getvalue()


def compress(files: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """Each PDF or picture made lighter; other files unchanged. Names stay unique."""
    result, used = [], set()
    for name, raw in files:
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf":
            raw = compress_pdf(raw)
        elif suffix in IMAGE_SUFFIXES:
            name, raw = compress_image(name, raw)
        stem, suffix, number = Path(name).stem, Path(name).suffix, 2
        while name.lower() in used:
            name, number = f"{stem} ({number}){suffix}", number + 1
        used.add(name.lower())
        result.append((name, raw))
    return result


def zip_files(files: list[tuple[str, bytes]]) -> bytes:
    """One zip holding the files under their names."""
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, raw in files:
            archive.writestr(name.replace("/", "-").replace("\\", "-"), raw)
    return out.getvalue()


def total_size(files: list[tuple[str, bytes]]) -> int:
    return sum(len(raw) for _, raw in files)
