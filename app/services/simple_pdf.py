"""Tiny PDF writer for one-page text documents (receipts, notices, letters).

No dependency: standard Helvetica fonts, WinAnsi encoding (French accents and €), A4 pages,
automatic line wrapping and page breaks. Enough for documents a tenant prints or files.
"""

from __future__ import annotations

from dataclasses import dataclass

A4 = (595.28, 841.89)
MARGIN = 56.0
# Highlighter colours (RGB 0-1), as in a draft read before signing.
HIGHLIGHTS = {"yellow": (1.0, 0.95, 0.35), "orange": (1.0, 0.78, 0.45)}
# Marks around a part of a line to highlight in orange (not printed): « le ⟦…⟧ ».
MARK_START, MARK_END = "\ue000", "\ue001"


def mark(text: str) -> str:
    """``text`` highlighted in orange inside its line."""
    return f"{MARK_START}{text}{MARK_END}"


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
    # Highlight the whole line: « yellow » or « orange » (see HIGHLIGHTS).
    highlight: str | None = None


def _encode(text: str) -> bytes:
    text = text.replace(MARK_START, "").replace(MARK_END, "")
    raw = text.replace("’", "'").replace(" ", " ").replace(" ", " ")
    data = raw.encode("cp1252", errors="replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


# Helvetica and Helvetica-Bold advance widths (Adobe font metrics, per 1000 em) for ASCII 32-126;
# accented letters take their base letter's width.
_ASCII = "".join(chr(code) for code in range(32, 127))
_REGULAR = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, *[556] * 10, 278, 278,
            584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667,
            778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556,
            278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500,
            334, 260, 334, 584]
_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, *[556] * 10, 333, 333,
         584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667,
         778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556,
         333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500,
         389, 280, 389, 584]
_METRICS = {False: dict(zip(_ASCII, _REGULAR)), True: dict(zip(_ASCII, _BOLD))}
_OTHERS = {"€": 556, "«": 556, "»": 556, "…": 1000, "’": 222, "‘": 222, "—": 1000, "–": 556, "°": 400, "²": 333,
           "œ": 944, "Œ": 1000, "æ": 889, "ç": 500, "Ç": 722, "\u00a0": 278, "\u202f": 278, "•": 350, "·": 278,
           "×": 584, "ß": 611, "≤": 584, "≥": 584}


def _char_width(ch: str, bold: bool) -> int:
    metrics = _METRICS[bold]
    if ch in metrics:
        return metrics[ch]
    if ch in _OTHERS:
        return _OTHERS[ch] + (56 if bold and ch in "çœ" else 0)
    import unicodedata

    base = unicodedata.normalize("NFD", ch)[:1]
    return metrics.get(base, 556)


def _width(text: str, size: float, bold: bool) -> float:
    """Helvetica width of ``text`` (for wrapping, alignment and highlights)."""
    text = text.replace(MARK_START, "").replace(MARK_END, "")
    return sum(_char_width(ch, bold) for ch in text) * size / 1000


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


def _bands(row: str, x: float, y: float, line: Line, marked: bool) -> tuple[list[bytes], bool]:
    """The highlight rectangles behind a row: the whole row, or its marked parts (a mark may
    continue on the next row). Returns them and whether a mark is still open."""
    def band(left: float, right: float, colour: str) -> bytes:
        r, g, b = HIGHLIGHTS[colour]
        return b"q %.2f %.2f %.2f rg %.2f %.2f %.2f %.2f re f Q" % (
            r, g, b, left - 1, y - line.size * 0.25, right - left + 2, line.size * 1.2)

    if line.highlight:
        return [band(x, x + _width(row, line.size, line.bold), line.highlight)], marked
    out, start, done = [], 0, ""
    for index, ch in enumerate(row + MARK_START):
        if ch in (MARK_START, MARK_END) or index == len(row):
            part = row[start:index]
            if marked and part.strip():
                left = x + _width(done, line.size, line.bold)
                out.append(band(left, left + _width(part, line.size, line.bold), "orange"))
            done += part
            start = index + 1
            if index < len(row):
                marked = ch == MARK_START
    return out, marked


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
        marked = False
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
            bands, marked = _bands(row, x, y, line, marked)
            pages[-1].extend(bands)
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
