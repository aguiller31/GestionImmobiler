"""« Dossier du bail »: the lease and its annexes in one PDF, to print, file or send.

The lease lists the annexes ticked on its form (services/lease_doc.ANNEXES); this module finds the
file of each one among the property's documents and joins them after the lease:
- a diagnostic (DPE, ERP, electricity…) through the document linked to the latest diagnostic of
  that kind (services/diagnostics.py);
- the entry report through the signed scan attached to the tenant's entry inspection;
- the inventory of a furnished home, if no document is chosen, printed from the inventory;
- any other annex through the latest document whose name holds its usual words (« notice »,
  « copropriété », « cautionnement »…).
Each guess can be replaced by another document of the property, or left out; the choices are kept
with the lease's options. PDFs are joined as they are; JPEG and PNG scans become a page each.
Nothing is stored unless the user saves the result in the documents.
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
    InventoryRoom,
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
GENERATED = "generated"  # the choice « printed by the app » (lease, inventory)


@dataclass
class Piece:
    key: str            # "lease" or an annex key
    label: str
    choice: str         # "" (left out), GENERATED, or a document id as text
    guess: str          # how the choice was found: "diagnostic", "inspection", "name", "saved", ""
    document: Document | None = None

    @property
    def missing(self) -> bool:
        return not self.choice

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

    def piece(key: str, label: str) -> Piece:
        if key in saved:
            choice = str(saved[key])
            if choice in ("", GENERATED) or choice in by_id:
                return Piece(key, label, choice, "saved", by_id.get(choice))
        if key == "lease":
            return Piece(key, label, GENERATED, "")
        diagnostic = latest.get(DIAGNOSTIC_ANNEXES.get(key, ""))
        if diagnostic is not None and str(diagnostic.document_id) in by_id:
            return Piece(key, label, str(diagnostic.document_id), "diagnostic", by_id[str(diagnostic.document_id)])
        if key == "inspection" and entry is not None and str(entry.source_document_id) in by_id:
            return Piece(key, label, str(entry.source_document_id), "inspection", by_id[str(entry.source_document_id)])
        document = _by_name(documents, key)
        if document is not None:
            return Piece(key, label, str(document.id), "name", document)
        if key == "inventory":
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
        if value == GENERATED and piece.key not in ("lease", "inventory"):
            value = ""
        if value not in ("", GENERATED) and value not in allowed:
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


def inventory_pdf(session: Session, property_: Property) -> bytes:
    """The furnished home's inventory as an annex: rooms, items, quantities and conditions."""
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
    if len(lines) == 2:
        lines.append(Line("L’inventaire de ce logement est vide.", space_before=12))
    lines.append(Line("Fait en autant d’exemplaires que de parties, signé avec le bail.", space_before=16))
    return render(lines, title="Inventaire", footer=property_.name)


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
          library_root: Path | None = None) -> tuple[bytes, list[str]]:
    """One PDF: a contents page, then each piece. Returns (PDF, problems): a file that cannot be
    read is left out and named in the problems instead of stopping the whole file."""
    from pypdf import PdfReader, PdfWriter  # noqa: PLC0415

    parts: list[tuple[str, PdfReader]] = []
    problems: list[str] = []
    for piece in pieces:
        if piece.missing:
            continue
        try:
            if piece.key == "lease" and piece.generated:
                raw = lease_pdf
            elif piece.generated:
                raw = inventory_pdf(session, property_)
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
