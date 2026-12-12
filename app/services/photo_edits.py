"""Crop and drawing of a photo, kept as a few numbers instead of a new image.

A photo linked to an inventory item may carry *edits*: the part of the photo to show (crop) and
freehand strokes drawn on it. They are stored as JSON on the link, in fractions of the original
photo (so they fit the thumbnail and the full photo alike), and drawn over the untouched file
with an SVG: no image is ever re-encoded or stored twice.

    {"ratio": 1.333, "crop": [x, y, w, h], "strokes": [{"color": "#d62828", "width": 0.008,
     "points": [[x, y], ...]}]}

``ratio`` is the photo's width / height, measured by the editor (the database does not keep the
photos' sizes).
"""

from __future__ import annotations

import json

COLORS = ("#d62828", "#f4a100", "#1d6fd8", "#16a34a", "#111827", "#ffffff")
MAX_STROKES = 200
MAX_POINTS = 2000
MAX_TEXT = 200_000


def _fraction(value) -> float:
    number = float(value)
    if number != number or not -0.001 <= number <= 1.001:  # NaN or outside the photo
        raise ValueError("Coordonnée hors de la photo.")
    return round(min(1.0, max(0.0, number)), 4)


def normalize(raw: str | dict | None) -> str | None:
    """Checked, compact JSON of edits to store; None when there is nothing to keep (whole photo,
    no drawing). ValueError on anything malformed."""
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        if len(raw) > MAX_TEXT:
            raise ValueError("Dessin trop détaillé.")
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ValueError("Modifications illisibles.") from exc
    if not isinstance(raw, dict):
        raise ValueError("Modifications illisibles.")
    try:
        ratio = float(raw.get("ratio") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Format de la photo inconnu.") from exc
    if not 0.1 <= ratio <= 10:
        raise ValueError("Format de la photo inconnu.")
    result: dict = {"ratio": round(ratio, 4)}
    crop = raw.get("crop")
    if crop:
        try:
            x, y, w, h = (_fraction(value) for value in crop)
        except (TypeError, ValueError) as exc:
            raise ValueError("Recadrage invalide.") from exc
        w, h = min(w, 1 - x), min(h, 1 - y)
        if w < 0.02 or h < 0.02:
            raise ValueError("Le recadrage est trop petit.")
        if (x, y, w, h) != (0, 0, 1, 1):
            result["crop"] = [x, y, round(w, 4), round(h, 4)]
    strokes = raw.get("strokes") or []
    if not isinstance(strokes, list) or len(strokes) > MAX_STROKES:
        raise ValueError("Trop de traits.")
    kept = []
    for stroke in strokes:
        if not isinstance(stroke, dict):
            raise ValueError("Trait invalide.")
        color = str(stroke.get("color", "")).lower()
        if color not in COLORS:
            raise ValueError("Couleur de trait inconnue.")
        try:
            width = float(stroke.get("width", 0))
            points = [(_fraction(x), _fraction(y)) for x, y in stroke.get("points", [])]
        except (TypeError, ValueError) as exc:
            raise ValueError("Trait invalide.") from exc
        if not 0.001 <= width <= 0.06 or not points or len(points) > MAX_POINTS:
            raise ValueError("Trait invalide.")
        kept.append({"color": color, "width": round(width, 4), "points": [list(point) for point in points]})
    if kept:
        result["strokes"] = kept
    if len(result) == 1:
        return None  # only the ratio: the photo as it is
    return json.dumps(result, separators=(",", ":"))


def view(stored: str | None) -> dict | None:
    """What the templates draw: the SVG viewBox of the crop, its aspect ratio and the strokes as
    polyline points, in a space where the photo is ``ratio`` wide and 1 high."""
    if not stored:
        return None
    try:
        data = json.loads(stored)
        ratio = float(data["ratio"])
    except (ValueError, KeyError, TypeError):
        return None
    x, y, w, h = data.get("crop") or (0, 0, 1, 1)
    strokes = []
    for stroke in data.get("strokes", []):
        points = " ".join(f"{px * ratio:.4f},{py:.4f}" for px, py in stroke["points"])
        if len(stroke["points"]) == 1:  # a dot
            px, py = stroke["points"][0]
            points = f"{px * ratio:.4f},{py:.4f} {px * ratio + 0.0001:.4f},{py:.4f}"
        strokes.append({"color": stroke["color"], "width": stroke["width"], "points": points})
    return {
        "ratio": ratio,
        "viewbox": f"{x * ratio:.4f} {y:.4f} {w * ratio:.4f} {h:.4f}",
        "aspect": f"{w * ratio:.4f} / {h:.4f}",
        "strokes": strokes,
        "cropped": "crop" in data,
        "drawn": bool(strokes),
        "json": stored,
    }
