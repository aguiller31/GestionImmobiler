"""Progressive Web App: web app manifest, service worker versioning, app badge
and the list of folders offered when files are shared to the app.

The service worker and the manifest are served from the site root so that
their scope covers the whole application. Installing the app requires a
secure context: HTTPS, or http://localhost (see deploy/README-pi.md).
"""

import hashlib
import mimetypes
from datetime import date
from pathlib import Path

from sqlmodel import Session, select

from app.models import Folder, Property
from app.services import agenda as agenda_svc
from app.services import rent as rent_svc
from app.services.documents import ALLOWED_MIMES

APP_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = APP_DIR / "static"
SW_SOURCE = STATIC_DIR / "js" / "sw.js"
THEME_COLOR = "#f3f4f7"
BACKGROUND_COLOR = "#f3f4f7"

# Files the service worker keeps for offline use (the page shell). Versioned
# URLs are added by the worker itself.
PRECACHE = [
    "/offline",
    "/static/vendor/pico.min.css",
    "/static/fonts/instrument-sans.woff2",
    "/static/vendor/htmx.min.js",
    "/static/favicon.svg",
    "/static/icons.svg",
    "/static/pwa/icon-192.png",
]
# Fingerprinted with the asset version: the worker caches them by version.
VERSIONED = ["/static/css/app.css", "/static/css/design.css", "/static/js/ui.js", "/static/js/picker.js", "/static/js/help.js",
             "/static/js/pwa.js"]


def _digest(paths) -> str:
    digest = hashlib.sha256()
    for path in paths:
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def asset_version() -> str:
    """Changes whenever a stylesheet or script of the shell changes."""
    return _digest(STATIC_DIR / name.removeprefix("/static/") for name in VERSIONED)


def service_worker_source(version: str) -> str:
    """sw.js with its cache version and file lists filled in: a new version
    of any shell file installs a new worker (and the page offers to reload)."""
    worker_version = f"{version}-{_digest([SW_SOURCE])}"
    shell = PRECACHE + [f"{name}?v={version}" for name in VERSIONED]
    source = SW_SOURCE.read_text(encoding="utf-8")
    return (
        source.replace('"__VERSION__"', f'"{worker_version}"')
        .replace('["__PRECACHE__"]', "[" + ", ".join(f'"{url}"' for url in shell) + "]")
    )


def _extensions(mime: str) -> list[str]:
    found = sorted(set(mimetypes.guess_all_extensions(mime, strict=False)))
    return found or []


def accepted_files() -> dict[str, list[str]]:
    """MIME type -> extensions the document import accepts (file handlers)."""
    accepted = {}
    for mime in sorted(ALLOWED_MIMES):
        extensions = _extensions(mime)
        if extensions:
            accepted[mime] = extensions
    return accepted


def manifest() -> dict:
    """Web app manifest (W3C Manifest + current Chromium/WebKit members)."""
    icon = lambda src, size, purpose="any": {  # noqa: E731
        "src": src, "sizes": f"{size}x{size}", "type": "image/png", "purpose": purpose,
    }
    shortcut = lambda name, short, url, image, description: {  # noqa: E731
        "name": name, "short_name": short, "url": url, "description": description,
        "icons": [icon(f"/static/pwa/shortcut-{image}.png", 96)],
    }
    accepted = accepted_files()
    share_accept = sorted(set(accepted) | {ext for extensions in accepted.values() for ext in extensions})
    return {
        "id": "/",
        "name": "Gestion immobilière",
        "short_name": "Immobilier",
        "description": "Biens, locataires, loyers, documents, agenda et finances de vos locations.",
        "lang": "fr",
        "dir": "ltr",
        "start_url": "/?source=pwa",
        "scope": "/",
        "display": "standalone",
        "display_override": ["window-controls-overlay", "standalone", "minimal-ui"],
        "orientation": "any",
        "theme_color": THEME_COLOR,
        "background_color": BACKGROUND_COLOR,
        "categories": ["finance", "productivity", "business"],
        "prefer_related_applications": False,
        "icons": [
            {"src": "/static/favicon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
            icon("/static/pwa/icon-192.png", 192),
            icon("/static/pwa/icon-512.png", 512),
            icon("/static/pwa/icon-maskable-192.png", 192, "maskable"),
            icon("/static/pwa/icon-maskable-512.png", 512, "maskable"),
            icon("/static/pwa/icon-monochrome-512.png", 512, "monochrome"),
        ],
        "screenshots": [
            {"src": "/static/pwa/screenshot-wide.png", "sizes": "1280x800", "type": "image/png",
             "form_factor": "wide", "label": "Tableau de bord des biens"},
            {"src": "/static/pwa/screenshot-narrow.png", "sizes": "390x844", "type": "image/png",
             "form_factor": "narrow", "label": "Agenda des échéances sur téléphone"},
        ],
        "shortcuts": [
            shortcut("Agenda", "Agenda", "/agenda?source=shortcut", "agenda",
                     "Échéances, tâches et révisions de loyer"),
            shortcut("Finances", "Finances", "/finances?source=shortcut", "finances",
                     "Bilan de l’année et dépenses"),
            shortcut("Documents", "Documents", "/documents?source=shortcut", "documents",
                     "Tous les documents de vos biens"),
            shortcut("Importer un document", "Importer", "/share?source=shortcut", "import",
                     "Ranger un fichier dans un bien"),
        ],
        # Android / ChromeOS / Windows "Share" menu: files land on /share.
        "share_target": {
            "action": "/share-target",
            "method": "POST",
            "enctype": "multipart/form-data",
            "params": {
                "title": "title",
                "text": "text",
                "url": "url",
                "files": [{"name": "files", "accept": share_accept}],
            },
        },
        # Desktop: "Open with Gestion immobilière" on PDF, images, office files.
        "file_handlers": [{
            "action": "/share?source=file",
            "accept": accepted,
            "icons": [icon("/static/pwa/icon-192.png", 192)],
            "launch_type": "single-client",
        }],
        "launch_handler": {"client_mode": ["navigate-existing", "auto"]},
        "handle_links": "preferred",
        "edge_side_panel": {"preferred_width": 480},
    }


def badge_count(session: Session, properties: list[Property], today: date | None = None) -> int:
    """Things to act on now: overdue rents, and overdue agenda items (tasks,
    rent revisions, deposits to return). Shown on the installed app icon."""
    today = today or date.today()
    property_ids = [item.id for item in properties]
    if not property_ids:
        return 0
    late_rents = len(rent_svc.overdue_rents(session, property_ids, today))
    overdue = sum(1 for item in agenda_svc.upcoming(session, properties, today, 0) if item["overdue"])
    return late_rents + overdue


def folder_choices(session: Session, properties: list[Property]) -> dict[int, list[dict]]:
    """Folders of each property as « Parent › Child » paths (one query)."""
    property_ids = [item.id for item in properties]
    if not property_ids:
        return {}
    folders = session.exec(
        select(Folder).where(Folder.property_id.in_(property_ids)).order_by(Folder.sort_order, Folder.name)
    ).all()
    by_id = {folder.id: folder for folder in folders}

    def path(folder: Folder) -> str:
        parts, current, seen = [], folder, set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            parts.append(current.name)
            current = by_id.get(current.parent_id) if current.parent_id else None
        return " › ".join(reversed(parts))

    result: dict[int, list[dict]] = {item.id: [] for item in properties}
    for folder in folders:
        result[folder.property_id].append({"id": folder.id, "path": path(folder)})
    for items in result.values():
        items.sort(key=lambda item: item["path"].casefold())
    return result
