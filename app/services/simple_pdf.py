"""Tiny PDF writer for one-page text documents (receipts, notices, letters).

No dependency: standard Helvetica fonts, WinAnsi encoding (French accents and €), A4 pages,
automatic line wrapping and page breaks. Enough for documents a tenant prints or files.
"""

from __future__ import annotations

from dataclasses import dataclass

A4 = (595.28, 841.89)
MARGIN = 56.0


@dataclass
class Line:
    text: str = ""
    size: float = 10.5
    bold: bool = False
    align: str = "left"  # left, right, center
    space_before: float = 0.0
    # A JPEG (bytes, width px, height px) drawn instead of text, e.g. a signature.
    image: tuple[bytes, int, int] | None = None
    image_height: float = 48.0
    # Start this line on a new page (e.g. one form per person in the same PDF).
    new_page: bool = False


def _encode(text: str) -> bytes:
    raw = text.replace("’", "'").replace(" ", " ").replace(" ", " ")
    data = raw.encode("cp1252", errors="replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _width(text: str, size: float, bold: bool) -> float:
    """Approximate Helvetica width (good enough for wrapping and right alignment)."""
    narrow = sum(1 for ch in text if ch in "ilIjtf.,;:'!|() ")
    wide = sum(1 for ch in text if ch in "mwMW@%")
    caps = sum(1 for ch in text if ch.isupper()) - sum(1 for ch in text if ch in "IMW")
    normal = len(text) - narrow - wide - caps
    units = narrow * 0.28 + wide * 0.85 + caps * 0.68 + normal * 0.54
    units += text.count("…") * (1.0 - 0.54)  # the ellipsis is one em wide
    return units * size * (1.05 if bold else 1.0)


def _wrap(line: Line, max_width: float) -> list[str]:
    if not line.text:
        return [""]
    rows: list[str] = []
    for paragraph in line.text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if current and _width(candidate, line.size, line.bold) > max_width:
                rows.append(current)
                current = word
            else:
                current = candidate
        rows.append(current)
    return rows


def _edge(text: str, y: float, width: float) -> bytes:
    """A small grey line of text centred at height ``y`` (page header or footer)."""
    x = (width - _width(text, 8, False)) / 2
    return b"q 0.45 g BT /F1 8.0 Tf %.2f %.2f Td (" % (x, y) + _encode(text) + b") Tj ET Q"


def render(lines: list[Line], title: str = "", header: str = "", footer: str = "") -> bytes:
    """``header`` and ``footer`` are printed on every page; ``{page}`` and ``{pages}`` are replaced
    by the page number and the number of pages (e.g. « Page {page} sur {pages} — Paraphes : »)."""
    width, height = A4
    usable = width - 2 * MARGIN
    pages: list[list[bytes]] = [[]]
    y = height - MARGIN
    images: list[tuple[bytes, int, int]] = []
    for line in lines:
        if line.new_page and pages[-1]:
            pages.append([])
            y = height - MARGIN
        y -= line.space_before
        if line.image is not None:
            jpeg, pixel_width, pixel_height = line.image
            draw_height = line.image_height
            draw_width = min(draw_height * pixel_width / max(pixel_height, 1), usable / 2)
            draw_height = draw_width * pixel_height / max(pixel_width, 1)
            if y - draw_height < MARGIN:
                pages.append([])
                y = height - MARGIN
            y -= draw_height
            x = MARGIN
            if line.align == "right":
                x = width - MARGIN - draw_width
            elif line.align == "center":
                x = (width - draw_width) / 2
            images.append(line.image)
            pages[-1].append(b"q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q" % (draw_width, draw_height, x, y, len(images)))
            continue
        for row in _wrap(line, usable):
            leading = line.size * 1.35
            if y - leading < MARGIN:
                pages.append([])
                y = height - MARGIN
            y -= leading
            text_width = _width(row, line.size, line.bold)
            x = MARGIN
            if line.align == "right":
                x = width - MARGIN - text_width
            elif line.align == "center":
                x = (width - text_width) / 2
            font = b"/F2" if line.bold else b"/F1"
            pages[-1].append(
                b"BT " + font + b" %.1f Tf %.2f %.2f Td (" % (line.size, x, y) + _encode(row) + b") Tj ET"
            )

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # filled below
    pages_id = add(b"")
    regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    image_ids = [
        add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 "
            b"/Filter /DCTDecode /Length %d >>\nstream\n" % (pixel_width, pixel_height, len(jpeg)) + jpeg + b"\nendstream")
        for jpeg, pixel_width, pixel_height in images
    ]
    xobjects = b"".join(b"/Im%d %d 0 R " % (number, ref) for number, ref in enumerate(image_ids, start=1))
    resources = b"/Font << /F1 %d 0 R /F2 %d 0 R >>" % (regular, bold) + (b" /XObject << " + xobjects + b">>" if xobjects else b"")
    page_ids = []
    for number, content in enumerate(pages, start=1):
        edges = []
        if header:
            edges.append(_edge(header.format(page=number, pages=len(pages)), height - MARGIN / 2, width))
        if footer:
            edges.append(_edge(footer.format(page=number, pages=len(pages)), MARGIN / 2, width))
        stream = b"\n".join(content + edges)
        stream_id = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page_ids.append(add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] " % (pages_id, width, height)
            + b"/Resources << " + resources + b" >> /Contents %d 0 R >>" % stream_id
        ))
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    kids = b" ".join(b"%d 0 R" % page for page in page_ids)
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(page_ids)
    info = add(b"<< /Title (" + _encode(title) + b") /Producer (Gestion immobiliere) >>")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, catalog, info, xref
    )
    return bytes(out)
