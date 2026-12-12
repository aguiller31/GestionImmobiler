"""The letter telling a tenant of the yearly rent revision (IRL), as PDF, and the e-mail that
carries it: sent, or saved as a draft in the user's mailbox to be checked first.

Layout of a French business letter: sender top left, place and date top right, recipient
under it on the right, subject, the computation line by line, closing and signature.
"""

from __future__ import annotations

import re
from datetime import date

from app.models import Property, RentRevision, Tenant, User
from app.services import mailer
from app.services import signature as signature_svc
from app.services.identity import display_name, landlord_lines, person_name, tenant_address
from app.services.rent import MONTH_NAMES
from app.services.rent_mail import premises_line
from app.services.simple_pdf import Line, render


def _euros(cents: int) -> str:
    whole, rest = divmod(abs(cents), 100)
    return ("-" if cents < 0 else "") + f"{whole:,}".replace(",", " ") + f",{rest:02d} €"


def _index(value: float | None) -> str:
    return f"{value:.2f}".replace(".", ",") if value is not None else "—"


def long_date(day: date) -> str:
    return f"{'1er' if day.day == 1 else day.day} {MONTH_NAMES[day.month - 1].lower()} {day.year}"


def city_of(user: User) -> str | None:
    """The town of the user's postal address (« 31000 Toulouse » → Toulouse)."""
    for line in reversed((user.postal_address or "").splitlines()):
        match = re.search(r"\b\d{2}\s?\d{3}\s+(.+)$", line.strip())
        if match:
            return match.group(1).strip()
    return None


def _what(property_: Property) -> tuple[str, str]:
    """(subject word, legal basis) for the kind of property."""
    kind = getattr(property_.kind, "value", property_.kind)
    if kind == "parking":
        return "de l’emplacement de stationnement", "aux stipulations de votre bail"
    if kind == "cellar":
        return "de la cave", "aux stipulations de votre bail"
    return "du logement", ("aux dispositions de l’article 17-1 de la loi du 6 juillet 1989 "
                           "et à celles de votre bail")


def _quarter(revision: RentRevision, year: int | None) -> str:
    if not revision.irl_quarter:
        return f"IRL {year}" if year else "IRL"
    nth = "1er" if revision.irl_quarter == 1 else f"{revision.irl_quarter}e"
    return f"IRL du {nth} trimestre" + (f" {year}" if year else "")


def letter_data(property_: Property, tenant: Tenant, revision: RentRevision, landlord: User,
                today: date | None = None) -> dict:
    charges = revision.charges_cents if revision.charges_cents is not None else tenant.charges_cents
    what, legal = _what(property_)
    year = revision.irl_year
    return {
        "what": what, "legal": legal, "charges_cents": charges,
        "total_cents": revision.new_rent_cents + charges,
        "old_label": _quarter(revision, year - 1 if year else None),
        "new_label": _quarter(revision, year),
        "issued_on": today or date.today(),
        "sender": display_name(landlord, property_),
    }


def letter_pdf(property_: Property, tenant: Tenant, revision: RentRevision, landlord: User,
               today: date | None = None) -> bytes:
    data = letter_data(property_, tenant, revision, landlord, today)
    city = city_of(landlord)
    issued = long_date(data["issued_on"])
    effective = revision.effective_date.strftime("%d/%m/%Y")
    lines = [
        Line(data["sender"], bold=True),
        *[Line(text) for text in landlord_lines(landlord, property_)],
        Line(f"{city}, le {issued}" if city else f"Le {issued}", align="right", space_before=6),
        Line(_addressed(tenant), bold=True, align="right", space_before=18),
        *[Line(text, align="right") for text in tenant_address(tenant, property_)],
        *([Line(tenant.email, align="right")] if tenant.email else []),
        Line(f"Objet : Révision annuelle du loyer {data['what']}", bold=True, space_before=24),
        Line(f"Adresse de la location : {premises_line(property_)}"),
        Line(f"Bonjour {person_name_of(tenant)},", space_before=16),
        Line(
            f"Conformément {data['legal']}, conclu le {tenant.lease_start.strftime('%d/%m/%Y')}, le loyer est "
            "révisé chaque année en fonction de la variation de l’indice de référence des loyers (IRL) "
            "publié par l’INSEE.", space_before=8,
        ),
        Line(f"Date de la révision : {effective}", space_before=10),
        Line(f"{data['old_label']} : {_index(revision.irl_old)}"),
        Line(f"{data['new_label']} : {_index(revision.irl_new)}"),
        Line(f"Loyer actuel hors charges : {_euros(revision.old_rent_cents)}"),
        Line(
            f"Nouveau loyer : {_euros(revision.old_rent_cents)} × {_index(revision.irl_new)} / "
            f"{_index(revision.irl_old)} = {_euros(revision.new_rent_cents)} hors charges", bold=True,
        ),
        Line(
            f"À compter du {effective}, votre échéance mensuelle sera de {_euros(revision.new_rent_cents)} "
            + (f"+ {_euros(data['charges_cents'])} de provision pour charges, soit "
               f"{_euros(data['total_cents'])} charges comprises." if data["charges_cents"] else "(sans charges)."),
            space_before=10,
        ),
        Line("Je vous remercie par avance et vous prie d’agréer mes salutations distinguées.", space_before=10),
        Line("", space_before=8),
        *signature_svc.pdf_lines(landlord),
        Line(data["sender"], bold=True),
    ]
    return render(lines, title=f"Révision du loyer au {effective}")


def _addressed(tenant: Tenant) -> str:
    from app.services import civility  # noqa: PLC0415

    return civility.addressed(tenant.name, civility.gender_of(tenant))


def person_name_of(tenant: Tenant) -> str:
    """« Madame Martin » (from the tenant's contact), the name alone, or « Madame, Monsieur »."""
    from app.services import civility  # noqa: PLC0415

    return civility.called(tenant) or "Madame, Monsieur"


def filename(revision: RentRevision) -> str:
    return f"revision-loyer-{revision.effective_date.isoformat()}.pdf"


def mail_text(property_: Property, tenant: Tenant, revision: RentRevision, landlord: User) -> tuple[str, str]:
    """(subject, body) of the e-mail carrying the letter."""
    data = letter_data(property_, tenant, revision, landlord)
    effective = revision.effective_date.strftime("%d/%m/%Y")
    total = (f", soit {_euros(data['total_cents'])} charges comprises" if data["charges_cents"] else "")
    body = "\n".join([
        f"Bonjour {person_name_of(tenant)},", "",
        f"Vous trouverez ci-joint le courrier de révision annuelle du loyer {data['what']} "
        f"({premises_line(property_)}).", "",
        f"À compter du {effective}, le loyer passe de {_euros(revision.old_rent_cents)} à "
        f"{_euros(revision.new_rent_cents)} hors charges{total}.", "",
        "Bien cordialement,", "", person_name(landlord),
    ])
    return f"Révision annuelle du loyer — {property_.name}", body


def save_draft(session, landlord: User, property_: Property, tenant: Tenant, revision: RentRevision,
               timeout: int = 30, imap_factory=None) -> str:
    """Save the e-mail with the letter attached in the drafts of the user's mailbox."""
    subject, body = mail_text(property_, tenant, revision, landlord)
    return mailer.save_draft_as_user(
        session, landlord, [tenant.email] if tenant.email else [], subject, body,
        [(filename(revision), letter_pdf(property_, tenant, revision, landlord))],
        timeout=timeout, imap_factory=imap_factory,
    )
