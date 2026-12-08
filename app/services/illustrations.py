"""Small illustrations of a property shown when it has no photo yet (dashboard cards).

Each drawing depends on the kind of property (apartment block, house, open parking space, closed
box, cellar, other premises) and is varied from the property's id: colours, floors, windows, roof,
car, bay number… so that three parking spaces do not look the same. Pure SVG built on the server:
no image file, no request, a few hundred bytes per card. Only numbers and colours from the lists
below go into the markup, nothing typed by a user.
"""

from __future__ import annotations

import random
import re

from markupsafe import Markup

from app.models import PropertyKind

SKIES = ("#dbeafe", "#e0f2fe", "#ede9fe", "#fef3c7", "#ccfbf1", "#fce7f3")
WALLS = ("#f8fafc", "#fef3c7", "#e2e8f0", "#fde2e4", "#e7e5e4", "#dcfce7", "#e0e7ff")
ACCENTS = ("#1e3a8a", "#b45309", "#be123c", "#0f766e", "#6d28d9", "#334155", "#9a3412")
CARS = ("#dc2626", "#2563eb", "#16a34a", "#f59e0b", "#1f2937", "#94a3b8", "#7c3aed", "#0891b2")
GLASS = "#93c5fd"
LIT = "#fde68a"
HOUSE_WORDS = re.compile(r"\b(maison|villa|pavillon|long[eè]re|chalet|mas|fermette|bastide)\b", re.IGNORECASE)


def scene(property_) -> str:
    """Which drawing: apartment, house, parking, box, cellar or other."""
    kind = property_.kind
    if kind == PropertyKind.PARKING:
        return "box" if property_.enclosed else "parking"
    if kind == PropertyKind.CELLAR:
        return "cellar"
    if HOUSE_WORDS.search(f"{property_.name} {property_.notes or ''}"):
        return "house"
    return "apartment" if kind == PropertyKind.APARTMENT else "other"


def _rect(x, y, w, h, fill, rx=0, extra="") -> str:
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" fill="{fill}"{extra}/>'


def _tree(rng: random.Random, x: float, ground: float) -> str:
    size = rng.uniform(9, 14)
    green = rng.choice(("#16a34a", "#15803d", "#65a30d", "#059669"))
    return (_rect(x - 1.2, ground - size * 0.9, 2.4, size * 0.9, "#78350f")
            + f'<circle cx="{x:g}" cy="{ground - size * 1.25:.1f}" r="{size * 0.75:.1f}" fill="{green}"/>')


def _sky(rng: random.Random, ground: float) -> str:
    sky = rng.choice(SKIES)
    parts = [_rect(0, 0, 120, 120, sky)]
    if rng.random() < 0.5:  # sun or moon
        parts.append(f'<circle cx="{rng.uniform(15, 105):.0f}" cy="{rng.uniform(12, 24):.0f}" r="6" '
                     f'fill="{rng.choice(("#fbbf24", "#fde68a", "#ffffff"))}" opacity=".9"/>')
    parts.append(_rect(0, ground, 120, 120 - ground, rng.choice(("#bbf7d0", "#d9f99d", "#e5e7eb", "#d6d3d1"))))
    return "".join(parts)


def _apartment(rng: random.Random) -> str:
    ground = 104
    floors = rng.randint(3, 6)
    columns = rng.randint(2, 4)
    width = 18 + columns * 14
    left = (120 - width) / 2 + rng.uniform(-8, 8)
    floor_h = min(14, 76 / floors)
    top = ground - floors * floor_h - 6
    wall = rng.choice(WALLS)
    accent = rng.choice(ACCENTS)
    parts = [_sky(rng, ground), _rect(left, top, width, ground - top, wall, 1.5, ' stroke="#0f172a" stroke-opacity=".15"'),
             _rect(left - 2, top - 3, width + 4, 4, accent, 1)]
    balconies = rng.random() < 0.5
    for floor in range(floors):
        y = top + 6 + floor * floor_h
        for column in range(columns):
            x = left + 9 + column * 14
            parts.append(_rect(x, y, 7, floor_h * 0.55, LIT if rng.random() < 0.3 else GLASS, 0.8))
            if balconies and floor < floors - 1:
                parts.append(_rect(x - 1.5, y + floor_h * 0.55, 10, 1.6, accent))
    door_x = left + width / 2 - 4
    parts.append(_rect(door_x, ground - 11, 8, 11, accent, 1))
    if rng.random() < 0.7:
        side = left - 10 if left > 22 else left + width + 10
        parts.append(_tree(rng, side, ground))
    return "".join(parts)


def _house(rng: random.Random) -> str:
    ground = 100
    width = rng.uniform(52, 70)
    left = (120 - width) / 2 + rng.uniform(-6, 6)
    height = rng.uniform(28, 36)
    top = ground - height
    wall = rng.choice(WALLS)
    roof = rng.choice(("#b91c1c", "#9a3412", "#334155", "#78350f", "#475569"))
    accent = rng.choice(ACCENTS)
    peak = top - rng.uniform(18, 26)
    parts = [_sky(rng, ground)]
    if rng.random() < 0.6:  # chimney
        parts.append(_rect(left + width * 0.68, peak + 6, 6, 16, "#57534e"))
    parts += [
        _rect(left, top, width, height, wall, 0, ' stroke="#0f172a" stroke-opacity=".15"'),
        f'<path d="M{left - 5:.1f} {top:.1f}L{left + width / 2:.1f} {peak:.1f}L{left + width + 5:.1f} {top:.1f}Z" fill="{roof}"/>',
    ]
    door_x = left + rng.uniform(0.15, 0.6) * width
    parts.append(_rect(door_x, ground - 16, 9, 16, accent, 1))
    for _ in range(rng.randint(1, 3)):
        x = left + rng.uniform(0.05, 0.8) * width
        if abs(x - door_x) < 12:
            continue
        parts.append(_rect(x, top + 7, 9, 9, LIT if rng.random() < 0.3 else GLASS, 1, ' stroke="#fff" stroke-width="1.2"'))
    if rng.random() < 0.6:
        parts.append(f'<circle cx="{left + width / 2:.1f}" cy="{top - 7:.1f}" r="3.2" fill="{GLASS}" stroke="#fff"/>')
    if rng.random() < 0.6:  # fence
        for x in range(4, 118, 6):
            parts.append(_rect(x, ground - 5, 2, 7, "#fafaf9", 0.5, ' stroke="#a8a29e" stroke-width=".4"'))
    elif rng.random() < 0.8:
        parts.append(_tree(rng, 12 if left > 25 else 108, ground))
    return "".join(parts)


def _car(rng: random.Random, x: float, y: float, color: str) -> str:
    """A car seen from above, its front towards the top, centred on (x, y)."""
    length = rng.uniform(30, 38)
    width = rng.uniform(15, 18)
    left, top = x - width / 2, y - length / 2
    parts = [
        _rect(left, top, width, length, color, 4.5),
        _rect(left + 2, top + length * 0.22, width - 4, length * 0.17, "#1e293b", 2),  # windscreen
        _rect(left + 2.5, top + length * 0.68, width - 5, length * 0.11, "#1e293b", 1.5),  # rear window
    ]
    if rng.random() < 0.4:  # sunroof or racing stripe
        parts.append(_rect(x - 1.5, top + 1, 3, length - 2, "#ffffff", 1, ' opacity=".55"'))
    return "".join(parts)


def _parking(rng: random.Random, number: str) -> str:
    asphalt = rng.choice(("#475569", "#4b5563", "#525252", "#3f3f46"))
    bay_w = 32
    parts = [_rect(0, 0, 120, 120, asphalt)]
    first = 60 - bay_w * 1.5 + rng.uniform(-10, 10)
    for index in range(4):
        x = first + index * bay_w
        parts.append(_rect(x - 1, 14, 2, 76, "#f8fafc"))
    parts.append(_rect(first, 88, bay_w * 3, 2, "#f8fafc"))
    mine = rng.randint(0, 2)
    for index in range(3):
        centre = first + index * bay_w + bay_w / 2
        if index == mine:
            parts.append(_rect(centre - bay_w / 2 + 2, 15, bay_w - 4, 72, "#fbbf24", 2, ' opacity=".18"'))
            if rng.random() < 0.75:
                parts.append(_car(rng, centre, 52, rng.choice(CARS)))
            parts.append(f'<text x="{centre:.1f}" y="104" text-anchor="middle" font-family="system-ui,sans-serif" '
                         f'font-weight="700" font-size="11" fill="#fbbf24">{number}</text>')
        elif rng.random() < 0.55:
            parts.append(_car(rng, centre, 52, rng.choice(CARS)))
    return "".join(parts)


def _box(rng: random.Random, number: str) -> str:
    wall = rng.choice(("#e7e5e4", "#d6d3d1", "#e2e8f0", "#fde68a", "#cbd5e1"))
    door = rng.choice(("#94a3b8", "#64748b", "#1e3a8a", "#9a3412", "#0f766e", "#e5e7eb"))
    parts = [_rect(0, 0, 120, 120, wall), _rect(0, 100, 120, 20, "#6b7280")]
    left, width = 22 + rng.uniform(-6, 6), 76
    parts.append(_rect(left - 3, 34, width + 6, 66, "#57534e", 1))
    parts.append(_rect(left, 37, width, 63, door))
    for y in range(41, 100, 6):  # up-and-over door slats
        parts.append(_rect(left, y, width, 1.2, "#0f172a", 0, ' opacity=".18"'))
    parts.append(_rect(left + width / 2 - 6, 80, 12, 3, "#0f172a", 1.5, ' opacity=".45"'))
    parts.append(_rect(left + width / 2 - 12, 18, 24, 13, "#ffffff", 2, ' stroke="#334155" stroke-width="1"'))
    parts.append(f'<text x="{left + width / 2:.1f}" y="28" text-anchor="middle" font-family="system-ui,sans-serif" '
                 f'font-weight="700" font-size="9" fill="#334155">{number}</text>')
    if rng.random() < 0.5:
        parts.append(f'<circle cx="{left + width + 9:.1f}" cy="30" r="3" fill="#fde68a" stroke="#57534e"/>')
    return "".join(parts)


def _cellar(rng: random.Random) -> str:
    stone = rng.choice(("#a8a29e", "#d6d3d1", "#b45309", "#9ca3af"))
    parts = [_rect(0, 0, 120, 120, "#44403c")]
    for row, y in enumerate(range(0, 120, 8)):
        offset = 0 if row % 2 else 7
        for x in range(-offset, 120, 14):
            shade = rng.uniform(0.55, 0.95)
            parts.append(_rect(x + 0.6, y + 0.6, 12.8, 6.8, stone, 1, f' opacity="{shade:.2f}"'))
    door = rng.choice(("#78350f", "#92400e", "#57534e", "#1e3a8a"))
    left = 38 + rng.uniform(-8, 8)
    parts.append(f'<path d="M{left:.1f} 112V54a22 22 0 0 1 44 0V112Z" fill="#1c1917"/>')
    parts.append(f'<path d="M{left + 3:.1f} 112V55a19 19 0 0 1 38 0V112Z" fill="{door}"/>')
    for x in (12, 22, 32):
        parts.append(_rect(left + x - 0.6, 40, 1.2, 72, "#000000", 0, ' opacity=".25"'))
    parts.append(f'<circle cx="{left + 33:.1f}" cy="86" r="2" fill="#fbbf24"/>')
    if rng.random() < 0.6:  # lamp
        x = left + 52 if left < 50 else left - 10
        parts.append(f'<circle cx="{x:.1f}" cy="44" r="4" fill="#fde68a"/>'
                     f'<circle cx="{x:.1f}" cy="44" r="10" fill="#fde68a" opacity=".2"/>')
    return "".join(parts)


def _other(rng: random.Random) -> str:
    ground = 102
    parts = [_sky(rng, ground)]
    left, width = 18 + rng.uniform(-6, 6), 84
    wall = rng.choice(WALLS)
    parts.append(_rect(left, 40, width, ground - 40, wall, 1, ' stroke="#0f172a" stroke-opacity=".15"'))
    stripe_a, stripe_b = rng.choice(ACCENTS), "#ffffff"
    for index in range(7):
        parts.append(_rect(left - 4 + index * (width + 8) / 7, 46, (width + 8) / 7, 9,
                           stripe_a if index % 2 == 0 else stripe_b))
    parts.append(_rect(left + 8, 60, width * 0.45, 30, GLASS, 1))
    parts.append(_rect(left + width * 0.62, 62, 18, ground - 62, rng.choice(ACCENTS), 1))
    parts.append(_rect(left + 14, 30, width - 28, 8, "#ffffff", 2, ' stroke="#334155" stroke-width=".8"'))
    return "".join(parts)


def property_art(property_) -> Markup:
    """The SVG illustration of a property without photo (decorative: aria-hidden)."""
    seed = (property_.id or 0) * 7919 + len(property_.name or "")
    rng = random.Random(seed)
    kind = scene(property_)
    raw_number = re.sub(r"\D", "", property_.lot or "")[:3]
    number = raw_number or str((property_.id or 0) % 90 + 10)
    body = {
        "apartment": lambda: _apartment(rng),
        "house": lambda: _house(rng),
        "parking": lambda: _parking(rng, number),
        "box": lambda: _box(rng, number),
        "cellar": lambda: _cellar(rng),
        "other": lambda: _other(rng),
    }[kind]()
    return Markup(
        f'<svg class="property-art property-art-{kind}" viewBox="0 0 120 120" preserveAspectRatio="xMidYMid slice" '
        f'aria-hidden="true" focusable="false">{body}</svg>'
    )
