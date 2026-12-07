"""Suggested changes for a document (category, date, amount, supplier, a readable name), read
from its file name and, for a PDF, the text of its first pages.

Nothing is changed without the user: the suggestions are shown after an upload and in the
edit form, each with its own « Appliquer ». Plain rules, no model: cheap enough for a
Raspberry Pi, and the reason of each suggestion stays easy to guess.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path, PurePath

from sqlalchemy import text as sql_text
from sqlmodel import Session, func, select

from app.models import Document, DocumentCategory
from app.services.text import normalize

C = DocumentCategory
MAX_PAGES = 2
MAX_CHARS = 20_000
HEADER_CHARS = 3_000  # the issuer is named at the top of a bill

# (category, keywords). Keywords are normalized (lower case, no accents) and match at a word start.
_RULES: list[tuple[DocumentCategory, tuple[str, ...]]] = [
    (C.CERTIFICATES, ("attestation",)),
    (C.DIAGNOSTICS, ("diagnostic", "dpe", "performance energetique", "amiante", "plomb", "crep",
                     "termites", "etat des risques", "loi carrez", "surface habitable",
                     "etat de l'installation")),
    (C.TAXES, ("taxe fonciere", "avis d'imposition", "impots", "dgfip", "taxe d'habitation",
               "finances publiques")),
    (C.COPROPRIETE, ("syndic", "copropriete", "assemblee generale", "appel de fonds",
                     "proces verbal", "conseil syndical")),
    (C.FINANCING, ("offre de pret", "pret immobilier", "tableau d'amortissement", "echeancier",
                   "credit immobilier", "emprunt")),
    (C.ACQUISITION, ("acte de vente", "compromis", "promesse de vente", "notaire",
                     "acte authentique", "titre de propriete")),
    (C.LEASE_TENANTS, ("bail", "contrat de location", "quittance", "etat des lieux", "avenant",
                       "depot de garantie", "conge", "locataire", "dossier de candidature")),
    (C.UTILITY_BILLS, ("electricite", "edf", "engie", "totalenergies", "gaz", "veolia", "suez",
                       "saur", "facture d'eau", "eau potable", "internet", "box", "orange", "free",
                       "sfr", "bouygues", "abonnement", "consommation", "kwh", "avis d'echeance")),
    (C.INSURANCE, ("assurance", "conditions particulieres", "pno", "proprietaire non occupant",
                   "multirisque", "garantie loyers impayes", "sinistre")),
    (C.INVOICES_WORKS, ("devis", "travaux", "plombier", "plomberie", "electricien", "artisan",
                        "chaudiere", "ramonage", "reparation", "renovation", "peinture",
                        "menuiserie", "leroy merlin", "castorama", "bricomarche")),
    (C.PARKING, ("parking", "place de stationnement", "emplacement", "badge")),
]

# Issuers often found on landlords' papers, as written on a document.
_KNOWN_SUPPLIERS = (
    "EDF", "Engie", "TotalEnergies", "Ekwateur", "Veolia", "Suez", "Saur", "Eau de Paris",
    "Orange", "Free", "SFR", "Bouygues Telecom", "Sosh", "RED by SFR",
    "MAIF", "MACIF", "MAAF", "MATMUT", "GMF", "AXA", "Allianz", "Groupama", "Generali", "MMA",
    "Crédit Agricole", "BNP Paribas", "Société Générale", "LCL", "Caisse d'Épargne",
    "Banque Populaire", "Crédit Mutuel", "La Banque Postale", "Boursorama", "Fortuneo", "CIC",
    "Foncia", "Nexity", "Citya", "Orpi", "Century 21", "Garantme", "Action Logement", "Visale",
    "Leroy Merlin", "Castorama", "Brico Dépôt",
)

_LABELS = {
    C.UTILITY_BILLS: "Facture", C.INVOICES_WORKS: "Facture", C.INSURANCE: "Assurance",
    C.CERTIFICATES: "Attestation", C.DIAGNOSTICS: "Diagnostic", C.TAXES: "Impôts",
    C.COPROPRIETE: "Copropriété", C.FINANCING: "Prêt", C.ACQUISITION: "Acquisition",
    C.LEASE_TENANTS: "Bail", C.PARKING: "Parking", C.OTHER: "Document",
}
# The amount field is for bills: an amount on a lease or a diagnostic would only be noise.
_AMOUNT_CATEGORIES = {C.UTILITY_BILLS, C.INVOICES_WORKS, C.INSURANCE, C.TAXES, C.COPROPRIETE}

_MONTHS = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
           "septembre", "octobre", "novembre", "decembre")
_MONTH_LABELS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                 "septembre", "octobre", "novembre", "décembre")
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.](\d{1,2})[/.](\d{4}|\d{2})(?!\d)")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_COMPACT_DATE = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)")
_LONG_DATE = re.compile(r"(?<![\w])(1er|\d{1,2}) (" + "|".join(_MONTHS) + r") (\d{4})(?!\d)")
_DATE_HINTS = ("date", "emis", "emise", "le ", "du ", "fait a", "facture n")
_AMOUNT = re.compile(
    r"(?<![\d,.])(\d{1,3}(?:[   .]\d{3})+|\d+)(?:[,.](\d{2}))?(?!\d)\s*(€|eur\b|euros?\b)?"
)
_AMOUNT_HINTS = ("net a payer", "total ttc", "montant ttc", "montant total", "total a payer",
                 "a payer", "prime annuelle", "cotisation", "montant", "total", "prime")
_GENERIC_NAME = re.compile(
    r"^(scan|scanne|numerisation|img|image|dsc|pxl|photo|doc|document|file|fichier|ccf|cci|"
    r"sans titre|untitled|nouveau document|facture|piece jointe|attachment)?[\s\d()._-]*$"
)


def _fold(value: str) -> str:
    """normalize() for one line, keeping hyphens and slashes (dates) but no accents."""
    value = value.replace("’", "'").casefold()
    return "".join(ch for ch in unicodedata.normalize("NFKD", value) if not unicodedata.combining(ch))


def _has(words: str, keyword: str) -> bool:
    return f" {keyword}" in words


# ---------------------------------------------------------------- reading the text

def stored_text(session: Session, document_id: int) -> str | None:
    """The text the search index already extracted, if any."""
    if session.execute(sql_text("SELECT 1 FROM sqlite_master WHERE name = 'document_fts'")).first() is None:
        return None
    row = session.execute(sql_text("SELECT content FROM document_fts WHERE document_id = :id"),
                          {"id": document_id}).first()
    return row[0] if row else None


def read_text(document: Document, library_root: Path | None) -> str:
    """The text of the first pages of a PDF (none for images: there is no OCR)."""
    if document.mime != "application/pdf":
        return ""
    try:
        from pypdf import PdfReader

        from app.services.library import open_for_read

        with open_for_read(document, library_root) as source:
            reader = PdfReader(source)
            chunks, size = [], 0
            for page in reader.pages[:MAX_PAGES]:
                value = (page.extract_text() or "")[: MAX_CHARS - size]
                chunks.append(value)
                size += len(value)
                if size >= MAX_CHARS:
                    break
        return "\n".join(chunks)
    except Exception:  # an unreadable or encrypted PDF only means no suggestion from its text
        return ""


def text_for(session: Session, document: Document, library_root: Path | None,
             index_sensitive: bool = False) -> str:
    if document.is_sensitive and not index_sensitive:
        return ""  # same rule as the search index: a sensitive document is not read
    stored = stored_text(session, document.id)
    return stored if stored is not None else read_text(document, library_root)


# ---------------------------------------------------------------- guessing

def known_suppliers(session: Session, property_ids: list[int]) -> dict[str, tuple[str, DocumentCategory]]:
    """Suppliers already typed on the user's documents, with the category they are mostly filed in."""
    if not property_ids:
        return {}
    rows = session.exec(
        select(Document.supplier, Document.category, func.count())
        .where(Document.property_id.in_(property_ids), Document.supplier.is_not(None),
               Document.trashed_at.is_(None))
        .group_by(Document.supplier, Document.category)
    ).all()
    best: dict[str, tuple[str, DocumentCategory, int]] = {}
    for supplier, category, count in rows:
        key = normalize(supplier or "")
        if key and (key not in best or count > best[key][2]):
            best[key] = (supplier, category, count)
    return {key: (supplier, category) for key, (supplier, category, _n) in best.items()}


def guess_category(name_words: str, text_words: str, supplier_category: DocumentCategory | None = None
                   ) -> DocumentCategory | None:
    scores: dict[DocumentCategory, int] = {}
    for category, keywords in _RULES:
        score = sum(3 for keyword in keywords if _has(name_words, keyword))
        score += sum(1 for keyword in keywords if _has(text_words, keyword))
        if score:
            scores[category] = score
    if supplier_category and supplier_category != C.OTHER:
        scores[supplier_category] = scores.get(supplier_category, 0) + 2
    if not scores and (_has(name_words, "facture") or _has(text_words, "facture")):
        return C.INVOICES_WORKS
    if not scores:
        return None
    category, score = max(scores.items(), key=lambda item: item[1])  # first rule wins a tie
    return category


def _valid(year: int, month: int, day: int, today: date) -> date | None:
    if year < 100:
        year += 2000
    try:
        value = date(year, month, day)
    except ValueError:
        return None
    return value if date(1950, 1, 1) <= value <= today + timedelta(days=400) else None


def _dates_in(line: str, today: date) -> list[date]:
    folded = _fold(line)
    found: list[tuple[int, date | None]] = []
    found += [(m.start(), _valid(int(m[3]), int(m[2]), int(m[1]), today)) for m in _NUMERIC_DATE.finditer(folded)]
    found += [(m.start(), _valid(int(m[1]), int(m[2]), int(m[3]), today)) for m in _ISO_DATE.finditer(folded)]
    found += [(m.start(), _valid(int(m[3]), _MONTHS.index(m[2]) + 1, 1 if m[1] == "1er" else int(m[1]), today))
              for m in _LONG_DATE.finditer(re.sub(r"\s+", " ", folded))]
    return [value for _pos, value in sorted(found, key=lambda item: item[0]) if value]


def guess_date(name: str, content: str, today: date | None = None) -> date | None:
    today = today or date.today()
    stem = PurePath(name).stem
    in_name = _dates_in(stem, today) or [
        value for m in _COMPACT_DATE.finditer(stem) if (value := _valid(int(m[1]), int(m[2]), int(m[3]), today))
    ]
    if in_name:
        return in_name[0]
    first = None
    for line in content.splitlines()[:200]:
        dates = _dates_in(line, today)
        if not dates:
            continue
        if any(hint in _fold(line) for hint in _DATE_HINTS):
            return dates[0]
        first = first or dates[0]
    return first


def _cents(match: re.Match) -> int | None:
    whole = re.sub(r"[   .]", "", match[1])
    if not match[2] and not match[3]:
        return None  # a bare number (a reference, a year) is not an amount
    cents = int(whole) * 100 + int(match[2] or 0)
    return cents if 0 < cents < 100_000_000 else None


def guess_amount(content: str) -> int | None:
    lines = [_fold(line) for line in content.splitlines()[:300]]
    for hint in _AMOUNT_HINTS:
        for index, line in enumerate(lines):
            if hint not in line:
                continue
            # The amount may sit on the line itself or, in a table, on the next one.
            for candidate in (line[line.index(hint):], lines[index + 1] if index + 1 < len(lines) else ""):
                amounts = [value for m in _AMOUNT.finditer(candidate) if (value := _cents(m))]
                if amounts:
                    return amounts[0]
    return None


def guess_supplier(name_words: str, header_words: str, known: dict[str, tuple[str, DocumentCategory]]
                   ) -> tuple[str, DocumentCategory | None] | None:
    candidates = [(key, value, category) for key, (value, category) in known.items()]
    candidates += [(normalize(value), value, None) for value in _KNOWN_SUPPLIERS if normalize(value) not in known]
    candidates.sort(key=lambda item: -len(item[0]))  # « RED by SFR » before « SFR »
    for words in (name_words, header_words):
        for key, value, category in candidates:
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", words):
                return value, category
    return None


def is_generic_name(name: str) -> bool:
    stem = normalize(PurePath(name).stem)
    digits = sum(ch.isdigit() for ch in stem)
    return bool(_GENERIC_NAME.match(stem)) or (len(stem) > 0 and digits / len(stem) > 0.5)


def suggested_name(name: str, category: DocumentCategory | None, supplier: str | None, day: date | None) -> str:
    parts = [_LABELS[category or C.OTHER]]
    if supplier:
        parts.append(supplier)
    if day:
        parts.append(f"{_MONTH_LABELS[day.month - 1]} {day.year}")
    return " ".join(parts) + PurePath(name).suffix.lower()


def suggest(name: str, content: str = "", *, known: dict | None = None, today: date | None = None) -> dict:
    """Every value that can be guessed for a document named `name` with this text."""
    name_words = " " + normalize(PurePath(name).stem) + " "
    text_words = " " + normalize(content) + " "
    found = guess_supplier(name_words, " " + normalize(content[:HEADER_CHARS]) + " ", known or {})
    supplier, supplier_category = found if found else (None, None)
    category = guess_category(name_words, text_words, supplier_category)
    day = guess_date(name, content, today)
    result: dict = {}
    if category:
        result["category"] = category
    if day:
        result["doc_date"] = day
    if supplier:
        result["supplier"] = supplier
    if content and category in _AMOUNT_CATEGORIES:
        amount = guess_amount(content)
        if amount:
            result["amount_cents"] = amount
    if is_generic_name(name) and (category or supplier):
        result["display_name"] = suggested_name(name, category, supplier, day)
    return result


def changes(document: Document, suggestion: dict) -> dict:
    """The suggested values that differ from the document's own."""
    return {field: value for field, value in suggestion.items() if getattr(document, field) != value}


def for_document(session: Session, document: Document, library_root: Path | None, *,
                 property_ids: list[int], index_sensitive: bool = False, today: date | None = None) -> dict:
    content = text_for(session, document, library_root, index_sensitive)
    return changes(document, suggest(document.display_name, content,
                                     known=known_suppliers(session, property_ids), today=today))


def display(field: str, value) -> str:
    """How a suggested value reads in the interface."""
    if field == "doc_date":
        return value.strftime("%d/%m/%Y")
    if field == "amount_cents":
        whole, rest = divmod(value, 100)
        return f"{whole:,}".replace(",", " ") + f",{rest:02d} €"
    if field == "category":
        return value.value
    return str(value)


def form_value(field: str, value) -> str:
    """The value as the edit form's field takes it."""
    if field == "doc_date":
        return value.isoformat()
    if field == "amount_cents":
        return f"{value / 100:.2f}"
    if field == "category":
        return value.value
    return str(value)


FIELD_LABELS = {"display_name": "Nom", "category": "Catégorie", "doc_date": "Date",
                "amount_cents": "Montant", "supplier": "Fournisseur"}
FORM_FIELDS = {"display_name": "display_name", "category": "category", "doc_date": "doc_date",
               "amount_cents": "amount", "supplier": "supplier"}


def apply(session: Session, document: Document, suggestion: dict, library_root: Path | None) -> Document:
    """Apply suggested values to a document, through the same checks as the edit form."""
    from app.services.documents import list_document_tags, update_document

    values = {field: form_value(field, value) for field, value in suggestion.items()}
    current_amount = f"{document.amount_cents / 100:.2f}" if document.amount_cents is not None else ""
    return update_document(
        session, document,
        values.get("display_name", document.display_name),
        values.get("category", document.category.value),
        values.get("doc_date", document.doc_date.isoformat() if document.doc_date else ""),
        values.get("amount_cents", current_amount),
        values.get("supplier", document.supplier or ""),
        document.notes or "",
        ", ".join(list_document_tags(session, document.id)),
        rename_file="display_name" in values,
        library_root=library_root,
    )
