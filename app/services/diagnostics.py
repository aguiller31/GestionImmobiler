"""Technical diagnostics of a property (« dossier de diagnostic technique ») and their validity.

Validity for a rental: DPE 10 years (those done before 2018 expired on 31/12/2022, those done
from 2018 to 30/06/2021 on 31/12/2024); electricity, gas and lead (CREP, when lead was found)
6 years; ERP (état des risques) 6 months; asbestos, surface and noise without expiry. The date
can be entered by hand when it differs (e.g. a lead-free CREP never expires).

Homes rated G by their DPE may not be rented (new leases, renewals) since 1 January 2025, F from
2028 and E from 2034.
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, select

from app.models import Diagnostic, Document, Property, PropertyKind

KINDS = {
    "dpe": "DPE (performance énergétique)",
    "erp": "État des risques (ERP)",
    "electricity": "Électricité",
    "gas": "Gaz",
    "lead": "Plomb (CREP)",
    "asbestos": "Amiante",
    "surface": "Surface habitable (Boutin)",
    "noise": "Bruit (aérodrome)",
    "termites": "Termites",
}
# Short guidance shown under the form for the selected kind.
KIND_HINTS = {
    "dpe": "Valable 10 ans ; ceux réalisés avant juillet 2021 ont expiré. Indiquez la classe énergie : G interdit à la location depuis 2025, F en 2028, E en 2034.",
    "erp": "Moins de 6 mois à la signature du bail : à refaire à chaque nouvelle location.",
    "electricity": "Installation de plus de 15 ans : valable 6 ans. Notez les anomalies relevées.",
    "gas": "Installation de plus de 15 ans : valable 6 ans. Notez les anomalies relevées.",
    "lead": "Logement construit avant 1949 : 6 ans si plomb détecté, sans limite si négatif (indiquez une date lointaine).",
    "asbestos": "Permis de construire avant juillet 1997 : sans limite de validité si aucun amiante.",
    "surface": "Surface habitable (loi Boutin) : sans limite tant qu'aucun travaux ne la modifie.",
    "noise": "Zone de bruit d'un aérodrome : à joindre au bail si le bien est concerné.",
    "termites": "Zone déclarée par arrêté préfectoral : moins de 6 mois à la signature.",
}
DPE_CLASSES = "ABCDEFG"
# First day a home with this DPE class may no longer be rented.
RENTAL_BANS = {"G": date(2025, 1, 1), "F": date(2028, 1, 1), "E": date(2034, 1, 1)}
SOON_DAYS = 90


def _plus(day: date, years: int = 0, months: int = 0) -> date:
    import calendar

    index = day.year * 12 + day.month - 1 + years * 12 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def default_validity(kind: str, done_on: date) -> date | None:
    if kind == "dpe":
        if done_on < date(2018, 1, 1):
            return min(date(2022, 12, 31), _plus(done_on, years=10))
        if done_on < date(2021, 7, 1):
            return date(2024, 12, 31)
        return _plus(done_on, years=10)
    if kind in ("electricity", "gas", "lead"):
        return _plus(done_on, years=6)
    if kind in ("erp", "termites"):
        return _plus(done_on, months=6)
    return None


def parse_form(form, session: Session | None = None, property_id: int | None = None) -> dict:
    kind = str(form.get("kind", ""))
    if kind not in KINDS:
        raise ValueError("Choisissez le type de diagnostic.")

    def day(key: str) -> date | None:
        raw = str(form.get(key, "")).strip()
        try:
            return date.fromisoformat(raw) if raw else None
        except ValueError as exc:
            raise ValueError("Date invalide.") from exc

    done_on = day("done_on")
    if done_on is None:
        raise ValueError("Indiquez la date du diagnostic.")
    if done_on > date.today():
        raise ValueError("La date du diagnostic ne peut pas être dans le futur.")
    valid_until = day("valid_until") or default_validity(kind, done_on)
    if valid_until is not None and valid_until < done_on:
        raise ValueError("La fin de validité doit suivre la date du diagnostic.")
    dpe_class = str(form.get("dpe_class", "")).strip().upper() or None
    if kind != "dpe":
        dpe_class = None
    elif dpe_class is not None and dpe_class not in DPE_CLASSES:
        raise ValueError("Classe énergie invalide (A à G).")
    raw_document = str(form.get("document_id", "")).strip()
    document_id = int(raw_document) if raw_document.isdigit() else None
    if document_id is not None and session is not None:
        document = session.get(Document, document_id)
        if document is None or document.property_id != property_id or document.trashed_at is not None:
            raise ValueError("Ce document n’appartient pas à ce bien.")
    return {
        "kind": kind, "done_on": done_on, "valid_until": valid_until, "dpe_class": dpe_class,
        "notes": str(form.get("notes", "")).strip()[:500] or None, "document_id": document_id,
    }


def add(session: Session, property_id: int, values: dict) -> Diagnostic:
    diagnostic = Diagnostic(property_id=property_id, **values)
    session.add(diagnostic)
    session.commit()
    session.refresh(diagnostic)
    return diagnostic


def update(session: Session, diagnostic: Diagnostic, values: dict) -> Diagnostic:
    for key, value in values.items():
        setattr(diagnostic, key, value)
    session.add(diagnostic)
    session.commit()
    session.refresh(diagnostic)
    return diagnostic


def form_of(diagnostic: Diagnostic) -> dict:
    """The edit form's values."""
    return {
        "kind": diagnostic.kind, "done_on": diagnostic.done_on.isoformat(),
        "valid_until": diagnostic.valid_until.isoformat() if diagnostic.valid_until else "",
        "dpe_class": diagnostic.dpe_class or "", "notes": diagnostic.notes or "",
        "document_id": str(diagnostic.document_id or ""),
    }


def get(session: Session, property_id: int, diagnostic_id: int) -> Diagnostic:
    diagnostic = session.get(Diagnostic, diagnostic_id)
    if diagnostic is None or diagnostic.property_id != property_id:
        raise LookupError("Diagnostic introuvable")
    return diagnostic


def delete(session: Session, diagnostic: Diagnostic) -> None:
    session.delete(diagnostic)
    session.commit()


def list_for(session: Session, property_id: int) -> list[Diagnostic]:
    return list(session.exec(
        select(Diagnostic).where(Diagnostic.property_id == property_id)
        .order_by(Diagnostic.kind, Diagnostic.done_on.desc())
    ).all())


def status(diagnostic: Diagnostic, today: date | None = None) -> str:
    """« expired », « soon » (within 90 days) or « valid »."""
    today = today or date.today()
    if diagnostic.valid_until is None:
        return "valid"
    if diagnostic.valid_until < today:
        return "expired"
    return "soon" if (diagnostic.valid_until - today).days <= SOON_DAYS else "valid"


def latest_by_kind(rows: list[Diagnostic]) -> dict[str, Diagnostic]:
    latest: dict[str, Diagnostic] = {}
    for row in rows:
        if row.kind not in latest or row.done_on > latest[row.kind].done_on:
            latest[row.kind] = row
    return latest


def rental_ban(property_: Property, latest: dict[str, Diagnostic]) -> tuple[str, date] | None:
    """(DPE class, date) when the latest DPE makes the home unrentable now or later."""
    if property_.kind in (PropertyKind.PARKING, PropertyKind.CELLAR):
        return None
    dpe = latest.get("dpe")
    if dpe is None or dpe.dpe_class not in RENTAL_BANS:
        return None
    return dpe.dpe_class, RENTAL_BANS[dpe.dpe_class]
