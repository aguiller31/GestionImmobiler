"""« Dossier du bail »: the lease and its annexes in one PDF, to print, file or send.

The lease lists the annexes ticked on its form (services/lease_doc.ANNEXES); this module finds the
file of each one among the property's documents and joins them after the lease:
- a diagnostic (DPE, ERP, electricity…) through the document linked to the latest diagnostic of
  that kind (services/diagnostics.py);
- the entry report through the signed scan attached to the tenant's entry inspection;
- the inventory of a furnished home, if no document is chosen, printed from the inventory;
- any other annex through the latest document whose name holds its usual words (« notice »,
  « copropriété », « cautionnement »…).
Each guess can be replaced by another document of the property, left out, or marked « transmise par
e-mail »; the choices are kept with the lease's options. PDFs are joined as they are; JPEG and PNG
scans become a page each. Nothing is stored unless the user saves the result in the documents.

After the signing (``mail_plan``), one e-mail to the tenants and guarantors carries the scanned
signed lease, each guarantor's signed deed and the annexes marked « transmise par e-mail », each
file chosen like those of the file, plus any other document of the property.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from sqlmodel import Session, select

from app.inventory_enums import INVENTORY_CONDITION_LABELS
from app.models import (
    Document,
    Inspection,
    InspectionKind,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    Photo,
    Property,
    Tenant,
)
from app.services import diagnostics, lease_doc, library
from app.services.simple_pdf import Line, render
from app.services.text import normalize

# Annex → diagnostic kind (services/diagnostics.KINDS).
DIAGNOSTIC_ANNEXES = {
    "dpe": "dpe", "erp": "erp", "crep": "lead", "electricity": "electricity", "gas": "gas",
    "asbestos": "asbestos", "noise": "noise", "surface": "surface",
}
# Annex → words of a document's name that make it that annex (normalized, all required).
NAME_HINTS = {
    "dpe": [("dpe",), ("performance", "energetique")],
    "erp": [("erp",), ("etat", "risques")],
    "crep": [("crep",), ("plomb",)],
    "electricity": [("electricite", "diagnostic"), ("installation", "electricite")],
    "gas": [("gaz", "diagnostic"), ("installation", "gaz")],
    "asbestos": [("amiante",)],
    "noise": [("bruit",)],
    "surface": [("surface", "habitable"), ("boutin",), ("mesurage",)],
    "notice": [("notice", "information"), ("notice",)],
    "inspection": [("etat", "lieux", "entree"), ("edl", "entree")],
    "inventory": [("inventaire",)],
    "copro": [("reglement", "copropriete"), ("copropriete",)],
    "guarantor": [("acte", "cautionnement"), ("cautionnement",)],
    "visale": [("visale",)],
    "rental_permit": [("permis", "louer"), ("autorisation", "location"), ("declaration", "location")],
    "neighbour_rents": [("loyers", "voisinage"), ("references", "loyers")],
    "repairs": [("reparations", "locatives")],
    "charges_list": [("charges", "recuperables")],
}
USABLE_MIMES = ("application/pdf", "image/jpeg", "image/png")
GENERATED = "generated"  # the choice « printed by the app » (lease, inventory, charges list)
# Annexes the app can print itself, used when no file is found for them.
PRINTED = ("inventory", "charges_list")
EMAIL = "email"  # the choice « sent by e-mail after the signing », cited in the contents


@dataclass
class Piece:
    key: str            # "lease" or an annex key
    label: str
    choice: str         # "" (left out), GENERATED, or a document id as text
    guess: str          # how the choice was found: "diagnostic", "inspection", "name", "saved", ""
    document: Document | None = None
    found: Document | None = None  # the file found for it, whatever was chosen (for the e-mail)
    found_how: str = ""

    @property
    def missing(self) -> bool:
        return not self.choice

    @property
    def by_mail(self) -> bool:
        return self.choice == EMAIL

    @property
    def generated(self) -> bool:
        return self.choice == GENERATED


def usable_documents(session: Session, property_id: int) -> list[Document]:
    """The property's documents that can be joined (PDF, JPEG, PNG), newest first."""
    return list(session.exec(
        select(Document)
        .where(Document.property_id == property_id, Document.trashed_at.is_(None), Document.mime.in_(USABLE_MIMES))
        .order_by(Document.id.desc())
    ).all())


def _by_name(documents: list[Document], key: str) -> Document | None:
    names = [(document, normalize(document.display_name)) for document in documents]
    for words in NAME_HINTS.get(key, []):
        for document, name in names:
            if all(word in name for word in words):
                return document
    return None


def plan(session: Session, property_: Property, tenant: Tenant, options: dict | None = None) -> list[Piece]:
    """The pieces of the file, lease first, then the ticked annexes in the lease's order."""
    options = options or lease_doc.load_options(property_, tenant)
    saved = lease_doc.stored(tenant).get("bundle") or {}
    documents = usable_documents(session, property_.id)
    by_id = {str(document.id): document for document in documents}
    latest = diagnostics.latest_by_kind(diagnostics.list_for(session, property_.id))
    entry = session.exec(
        select(Inspection)
        .where(Inspection.property_id == property_.id, Inspection.tenant_id == tenant.id,
               Inspection.kind == InspectionKind.ENTRY, Inspection.source_document_id.is_not(None))
        .order_by(Inspection.inspection_date.desc(), Inspection.id.desc())
    ).first()

    def guess(key: str) -> tuple[Document | None, str]:
        diagnostic = latest.get(DIAGNOSTIC_ANNEXES.get(key, ""))
        if diagnostic is not None and str(diagnostic.document_id) in by_id:
            return by_id[str(diagnostic.document_id)], "diagnostic"
        if key == "inspection" and entry is not None and str(entry.source_document_id) in by_id:
            return by_id[str(entry.source_document_id)], "inspection"
        document = _by_name(documents, key)
        return (document, "name") if document is not None else (None, "")

    def piece(key: str, label: str) -> Piece:
        found, how = guess(key) if key != "lease" else (None, "")
        if key in saved:
            choice = str(saved[key])
            if choice in ("", GENERATED) or choice in by_id or (choice == EMAIL and key != "lease"):
                return Piece(key, label, choice, "saved", by_id.get(choice), found, how)
        if key == "lease":
            return Piece(key, label, GENERATED, "")
        if found is not None:
            return Piece(key, label, str(found.id), how, found, found, how)
        if key in PRINTED:
            return Piece(key, label, GENERATED, "")
        return Piece(key, label, "", "")

    labels = dict(lease_doc.ANNEXES)
    return [piece("lease", "Bail"), *(piece(key, labels[key]) for key, _ in lease_doc.ANNEXES if key in options["annexes"])]


def remember_choices(tenant: Tenant, form, pieces: list[Piece], documents: list[Document]) -> list[Piece]:
    """Apply and keep the choices of the form (``doc_<key>``) for the next time."""
    allowed = {str(document.id): document for document in documents}
    # Only what differs from the guess is kept, so that a later diagnostic or scan is still found.
    choices = {key: value for key, value in (lease_doc.stored(tenant).get("bundle") or {}).items()}
    for piece in pieces:
        guessed = piece.choice if piece.guess != "saved" else None
        value = str(form.get(f"doc_{piece.key}", piece.choice)).strip()
        if value == GENERATED and piece.key not in ("lease", *PRINTED):
            value = ""
        if value == EMAIL and piece.key == "lease":
            value = ""
        if value not in ("", GENERATED, EMAIL) and value not in allowed:
            raise ValueError(f"Document invalide pour « {piece.label} ».")
        piece.choice, piece.document = value, allowed.get(value)
        if value == guessed:
            choices.pop(piece.key, None)
        else:
            choices[piece.key] = value
    stored = lease_doc.stored(tenant)
    stored["bundle"] = choices
    lease_doc.remember(tenant, stored)
    return pieces


def printed_pdf(session: Session, property_: Property, key: str, tenant: Tenant | None = None,
                photos_dir: Path | None = None, library_root: Path | None = None) -> bytes:
    """An annex printed by the app: the inventory, or the list of recoverable charges."""
    if key == "charges_list":
        from app.services import charges_list  # noqa: PLC0415

        return charges_list.pdf(property_, tenant)
    return inventory_pdf(session, property_, photos_dir, library_root)


def inventory_pdf(session: Session, property_: Property, photos_dir: Path | None = None,
                  library_root: Path | None = None) -> bytes:
    """The furnished home's inventory as an annex: rooms, items, quantities and conditions. With
    ``photos_dir`` (the data folder holding the photos' derivatives), each room is followed by its
    items' photos, cropped and drawn on as in the app, captioned with the items they show."""
    rooms = session.exec(
        select(InventoryRoom).where(InventoryRoom.property_id == property_.id)
        .order_by(InventoryRoom.sort_order, InventoryRoom.id)
    ).all()
    items = session.exec(
        select(InventoryItem).where(InventoryItem.property_id == property_.id, InventoryItem.is_active.is_(True))
        .order_by(InventoryItem.sort_order, InventoryItem.id)
    ).all()
    by_room: dict[int, list[InventoryItem]] = {}
    for item in items:
        by_room.setdefault(item.room_id, []).append(item)
    shown = _inventory_photos(session, rooms, by_room) if photos_dir is not None else {}
    lines = [Line("Inventaire et état détaillé du mobilier", size=15, bold=True, align="center"),
             Line(f"{property_.name} — {property_.address or ''}".strip(" —"), align="center", space_before=4)]
    for room in rooms:
        if room.id not in by_room:
            continue
        lines.append(Line(room.name, size=12, bold=True, space_before=12))
        for item in by_room[room.id]:
            detail = f" ({item.brand_model})" if item.brand_model else ""
            lines.append(Line(f"• {item.label}{detail} — quantité {item.quantity} — "
                              f"{INVENTORY_CONDITION_LABELS[item.condition]}"))
        for entry in shown.get(room.id, []):
            image = _photo_jpeg(entry["photo"], entry["edits"], photos_dir, library_root)
            if image is None:
                continue
            lines.append(Line(image=image, image_height=PHOTO_HEIGHT, space_before=8))
            lines.append(Line("Photo : " + ", ".join(entry["items"]), size=8.5, space_before=2))
    if len(lines) == 2:
        lines.append(Line("L’inventaire de ce logement est vide.", space_before=12))
    lines.append(Line("Fait en autant d’exemplaires que de parties, signé avec le bail.", space_before=16))
    return render(lines, title="Inventaire", footer=property_.name)


PHOTO_HEIGHT = 190.0  # points: a half-page-wide photo at most (simple_pdf caps the width)
PHOTO_PIXELS = 900     # longest side of a photo in the PDF: sharp on paper, light in an e-mail


def _inventory_photos(session: Session, rooms: list[InventoryRoom],
                      by_room: dict[int, list[InventoryItem]]) -> dict[int, list[dict]]:
    """The photos to print, room by room, as the inventory's report does (services.inventory):
    a photo shown the same way for several items once, captioned with all of them."""
    from app.services.inventory import report_photos  # noqa: PLC0415

    item_ids = [item.id for items in by_room.values() for item in items]
    if not item_ids:
        return {}
    links = session.exec(
        select(InventoryItemPhoto.item_id, InventoryItemPhoto.photo_id, InventoryItemPhoto.edits)
        .where(InventoryItemPhoto.item_id.in_(item_ids))
        .order_by(InventoryItemPhoto.item_id, InventoryItemPhoto.sort_order, InventoryItemPhoto.id)
    ).all()
    photos_by_item: dict[int, list[int]] = {}
    views: dict[str, dict] = {}
    for item_id, photo_id, edits in links:
        photos_by_item.setdefault(item_id, []).append(photo_id)
        if edits:
            views[f"{item_id}-{photo_id}"] = {"json": edits}
    photo_ids = {photo_id for ids in photos_by_item.values() for photo_id in ids}
    photos = {photo.id: photo for photo in session.exec(
        select(Photo).where(Photo.id.in_(photo_ids), Photo.trashed_at.is_(None))).all()} if photo_ids else {}
    shown: dict[int, list[dict]] = {}
    for room_id, entries in report_photos(rooms, by_room, photos_by_item, views).items():
        for entry in entries:
            if entry["photo_id"] in photos:
                shown.setdefault(room_id, []).append({
                    "photo": photos[entry["photo_id"]], "items": entry["items"],
                    "edits": entry["view"]["json"] if entry["view"] else None})
    return shown


def _photo_jpeg(photo: Photo, edits: str | None, photos_dir: Path,
                library_root: Path | None) -> tuple[bytes, int, int] | None:
    """The photo as a small JPEG with its drawing and crop applied; None if its file is gone."""
    import json  # noqa: PLC0415

    from PIL import Image, ImageDraw, ImageOps  # noqa: PLC0415

    from app.services.photos import photo_derivative_path  # noqa: PLC0415

    display = photo_derivative_path(photos_dir, photo.sha256, "display")
    try:
        source = display.open("rb") if display.is_file() else library.open_for_read(photo, library_root)
        with source, Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
    except (FileNotFoundError, OSError, ValueError):
        return None
    image.thumbnail((PHOTO_PIXELS * 2, PHOTO_PIXELS * 2))
    data = {}
    if edits:
        try:
            data = json.loads(edits)
        except ValueError:
            data = {}
    width, height = image.size
    strokes = data.get("strokes") or []
    if strokes:
        draw = ImageDraw.Draw(image)
        for stroke in strokes:
            points = [(x * width, y * height) for x, y in stroke.get("points", [])]
            size = max(1, round(float(stroke.get("width", 0.008)) * height))
            if len(points) == 1:
                (x, y), radius = points[0], size / 2
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=stroke.get("color"))
            elif points:
                draw.line(points, fill=stroke.get("color"), width=size, joint="curve")
    crop = data.get("crop")
    if crop:
        x, y, w, h = crop
        image = image.crop((round(x * width), round(y * height), round((x + w) * width), round((y + h) * height)))
    image.thumbnail((PHOTO_PIXELS, PHOTO_PIXELS))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=72, optimize=True)
    return out.getvalue(), image.width, image.height


def _image_pdf(raw: bytes) -> bytes:
    from PIL import Image  # noqa: PLC0415

    with Image.open(io.BytesIO(raw)) as image:
        page = image.convert("RGB")
        out = io.BytesIO()
        # As wide as an A4 page (8.27 in) whatever the scan's size.
        page.save(out, "PDF", resolution=max(72.0, page.width / 8.27))
    return out.getvalue()


def _read(document: Document, library_root: Path | None) -> bytes:
    with library.open_for_read(document, library_root) as source:
        return source.read()


def build(session: Session, property_: Property, pieces: list[Piece], lease_pdf: bytes,
          library_root: Path | None = None, tenant: Tenant | None = None) -> tuple[bytes, list[str]]:
    """One PDF: a contents page, then each piece. Returns (PDF, problems): a file that cannot be
    read is left out and named in the problems instead of stopping the whole file."""
    from pypdf import PdfReader, PdfWriter  # noqa: PLC0415

    parts: list[tuple[str, PdfReader]] = []
    problems: list[str] = []
    for piece in pieces:
        if piece.missing or piece.by_mail:
            continue
        try:
            if piece.key == "lease" and piece.generated:
                raw = lease_pdf
            elif piece.generated:
                raw = printed_pdf(session, property_, piece.key, tenant)
            else:
                raw = _read(piece.document, library_root)
                if piece.document.mime != "application/pdf":
                    raw = _image_pdf(raw)
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError("PDF protégé par un mot de passe")
            len(reader.pages)
        except Exception as exc:  # noqa: BLE001 — one bad file must not lose the others
            problems.append(f"{piece.label} : fichier illisible ({exc.__class__.__name__ if not str(exc) else exc}).")
            continue
        parts.append((piece.label, reader))

    contents = [Line("Dossier du bail", size=16, bold=True, align="center"),
                Line(f"{property_.name} — {property_.address or ''}".strip(" —"), align="center", space_before=4),
                Line("Pièces jointes", size=12, bold=True, space_before=18)]
    page = 2  # after this contents page
    for number, (label, reader) in enumerate(parts, start=1):
        count = len(reader.pages)
        span = f"page {page}" if count == 1 else f"pages {page} à {page + count - 1}"
        contents.append(Line(f"{number}. {label} — {span}", space_before=4))
        page += count
    by_mail = [piece.label for piece in pieces if piece.by_mail]
    if by_mail:
        contents.append(Line("Annexes citées au bail, transmises par e-mail", size=12, bold=True, space_before=14))
        contents.extend(Line(f"• {label}") for label in by_mail)
    left_out = [piece.label for piece in pieces if piece.missing]
    if left_out:
        contents.append(Line("Annexes citées au bail, remises à part", size=12, bold=True, space_before=14))
        contents.extend(Line(f"• {label}") for label in left_out)
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(render(contents, title="Dossier du bail"))))
    for label, reader in parts:
        writer.append(reader, outline_item=label)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), problems


# ---------------------------------------------------------------- after the signing: one e-mail
SIGNED_LEASE_HINTS = [("bail", "signe"), ("contrat", "location", "signe"), ("bail", "scan")]
MAIL_LIMIT_BYTES = 20 * 1024 * 1024  # under the 25 MB most mailboxes accept, encoding included


@dataclass
class MailPiece:
    key: str             # "signed_lease", "surety_<surety key>" or an annex key
    label: str
    document: Document | None
    send: bool
    guess: str           # "name", "diagnostic", "inspection", "file" (the lease file's choice), "saved", ""
    generated: bool = False  # printed by the app: the inventory with its photos, or the charges list

    @property
    def ready(self) -> bool:
        return self.generated or self.document is not None


def mail_documents(session: Session, property_id: int) -> list[Document]:
    """Every document of the property (any type can be attached), newest first."""
    return list(session.exec(
        select(Document).where(Document.property_id == property_id, Document.trashed_at.is_(None))
        .order_by(Document.id.desc())
    ).all())


def _named(documents: list[Document], hints: list[tuple[str, ...]], exclude: tuple[str, ...] = ()) -> Document | None:
    names = [(document, normalize(document.display_name)) for document in documents]
    for words in hints:
        for document, name in names:
            if all(word in name for word in words) and not any(word in name for word in exclude):
                return document
    return None


def mail_plan(session: Session, property_: Property, tenant: Tenant, options: dict | None = None,
              sureties: list | None = None) -> list[MailPiece]:
    """What the e-mail after the signing carries: the signed lease, each guarantor's signed deed,
    then the annexes marked « transmise par e-mail » in the lease file."""
    from app.services import surety_docs  # noqa: PLC0415

    options = options or lease_doc.load_options(property_, tenant)
    sureties = surety_docs.sureties(session, tenant, options) if sureties is None else sureties
    saved = lease_doc.stored(tenant).get("after_signing") or {}
    chosen, unsent = saved.get("files") or {}, set(saved.get("unsent") or [])
    documents = mail_documents(session, property_.id)
    by_id = {str(document.id): document for document in documents}

    def piece(key: str, label: str, found: Document | None, how: str, send: bool = True) -> MailPiece:
        if key in PRINTED and chosen.get(key, "" if found else GENERATED) == GENERATED:
            ticked = key not in unsent and (send or key in chosen)
            return MailPiece(key, label, None, ticked, "saved" if key in chosen else "", generated=True)
        if key in chosen and (chosen[key] == "" or chosen[key] in by_id):
            document, how = by_id.get(chosen[key]), "saved"
        else:
            document = found
        ticked = document is not None and key not in unsent and (send or key in chosen)
        return MailPiece(key, label, document, ticked, how if document else "")

    found = _named(documents, SIGNED_LEASE_HINTS, exclude=("projet",))
    pieces = [piece("signed_lease", "Bail signé (scan)", found, "name")]
    for surety in sureties:
        last = normalize(surety.name).split()[-1:] or [""]
        deed = (_named(documents, [("cautionnement", *last)]) if last[0] else None) or \
            (_named(documents, [("acte", "cautionnement"), ("cautionnement",)]) if len(sureties) == 1 else None)
        pieces.append(piece(f"surety_{surety.key}", f"Acte de cautionnement signé — {surety.name}", deed, "name"))
    for item in plan(session, property_, tenant, options):
        if not item.by_mail or (item.key == "guarantor" and sureties):
            continue  # the deeds are above, one per guarantor
        pieces.append(piece(item.key, item.label, item.found, item.found_how))
    if not any(item.key == "inventory" for item in pieces) and session.exec(
            select(InventoryItem.id).where(InventoryItem.property_id == property_.id,
                                           InventoryItem.is_active.is_(True)).limit(1)).first() is not None:
        # Offered whenever the home has an inventory, ticked once chosen.
        pieces.append(piece("inventory", INVENTORY_MAIL_LABEL, None, "", send=False))
    return pieces


INVENTORY_MAIL_LABEL = "Inventaire du mobilier avec photos"


def remember_mail_choices(tenant: Tenant, form, pieces: list[MailPiece], documents: list[Document]) -> list[Document]:
    """Apply and keep the e-mail's choices (``send_<key>``, ``file_<key>``); returns the other
    documents ticked (``extra``)."""
    allowed = {str(document.id): document for document in documents}
    files, unsent = {}, []
    for piece in pieces:
        default = GENERATED if piece.generated else (piece.document.id if piece.document else "")
        value = str(form.get(f"file_{piece.key}", default)).strip()
        piece.generated = piece.key in PRINTED and value == GENERATED
        if value and not piece.generated and value not in allowed:
            raise ValueError(f"Document invalide pour « {piece.label} ».")
        piece.document = allowed.get(value)
        piece.send = piece.ready and form.get(f"send_{piece.key}") is not None
        files[piece.key] = value
        if piece.ready and not piece.send:
            unsent.append(piece.key)
    extra_ids = form.getlist("extra") if hasattr(form, "getlist") else list(form.get("extra") or [])
    extras = []
    for raw in extra_ids:
        if str(raw) not in allowed:
            raise ValueError("Document invalide parmi les autres documents.")
        if allowed[str(raw)] not in extras:
            extras.append(allowed[str(raw)])
    stored = lease_doc.stored(tenant)
    stored["after_signing"] = {"files": files, "unsent": unsent}
    lease_doc.remember(tenant, stored)
    return extras


def attachment_name(document: Document) -> str:
    """The file name in the e-mail: the document's name, with its extension."""
    name = document.display_name.strip() or f"document-{document.id}"
    extension = Path(document.original_name or document.rel_path or "").suffix
    if extension and not name.lower().endswith(extension.lower()):
        name += extension
    return name


def mail_attachments(pieces: list[MailPiece], extras: list[Document], library_root: Path | None = None,
                     limit: int | None = MAIL_LIMIT_BYTES, generated: dict[str, tuple[str, bytes]] | None = None,
                     ) -> list[tuple[str, bytes]]:
    """The files of the ticked pieces and of the other documents, each once, under the mailbox's
    size limit. ``generated`` holds the files the app printed, by piece key: (file name, bytes).
    Raises ValueError naming what is unreadable or too large."""
    generated = generated or {}
    chosen: list[tuple[str, Document | str]] = []
    seen: set[int] = set()
    for label, document in [(piece.label, piece.key if piece.generated else piece.document)
                            for piece in pieces if piece.send] + \
            [(document.display_name, document) for document in extras]:
        if isinstance(document, str):
            chosen.append((label, document))
        elif document.id not in seen:
            seen.add(document.id)
            chosen.append((label, document))
    if not chosen:
        raise ValueError("Cochez au moins un fichier à envoyer.")
    attachments, used = [], set()
    for label, document in chosen:
        if isinstance(document, str):
            if document not in generated:
                raise ValueError(f"{label} : fichier non généré.")
            name, raw = generated[document]
        else:
            try:
                raw = _read(document, library_root)
            except (FileNotFoundError, OSError, ValueError) as exc:
                raise ValueError(f"{label} : fichier introuvable ou illisible.") from exc
            name = attachment_name(document)
        stem, suffix = Path(name).stem, Path(name).suffix
        number = 2
        while name.lower() in used:
            name, number = f"{stem} ({number}){suffix}", number + 1
        used.add(name.lower())
        attachments.append((name, raw))
    if limit is not None:
        check_size(attachments, limit)
    return attachments


def check_size(attachments: list[tuple[str, bytes]], limit: int = MAIL_LIMIT_BYTES) -> None:
    total = sum(len(raw) for _, raw in attachments)
    if total > limit:
        raise ValueError(f"Les fichiers pèsent {total / 1048576:.1f} Mo : au-delà de {limit // 1048576} Mo, la "
                         "plupart des messageries refusent l’e-mail. Cochez « Compresser les documents », décochez "
                         "des fichiers ou envoyez-les en deux fois.")


@dataclass
class Recipient:
    key: str
    label: str      # « Locataire », « Colocataire », « Caution »
    name: str
    email: str | None


def mail_recipients(session: Session, tenant: Tenant, sureties: list) -> list[Recipient]:
    """The people the signed lease concerns: the tenant, the co-tenants still there, the guarantors."""
    from datetime import date as _date  # noqa: PLC0415

    from app.services.cotenants import for_tenants  # noqa: PLC0415

    people = [Recipient("tenant", "Locataire", tenant.name, tenant.email)]
    today = _date.today()
    for row in for_tenants(session, [tenant.id]).get(tenant.id, []):
        if not row.left_on or row.left_on >= today:
            people.append(Recipient(f"cotenant{row.id}", "Colocataire", row.name, row.email))
    people += [Recipient(f"surety_{surety.key}", "Caution", surety.name, surety.email) for surety in sureties]
    return people


def parse_addresses(raw: str) -> list[str]:
    """Other addresses typed by hand, separated by commas, semicolons or spaces."""
    import re  # noqa: PLC0415

    addresses = [part.strip() for part in re.split(r"[,;\s]+", raw or "") if part.strip()]
    for address in addresses:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address) or len(address) > 254:
            raise ValueError(f"Adresse e-mail invalide : {address}")
    return addresses
