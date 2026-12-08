"""Labels of the roles a contact holds on a property, current or former (« ancien »).

A role is former when it was marked so, when it is « Ancien locataire », or when its end date
has passed. Former roles stay on the contact (history) but leave the emergency sheet.
"""

from __future__ import annotations

from datetime import date

from app.models import ContactProperty, ContactRole

ROLE_LABELS = {
    ContactRole.NOTARY: "Notaire",
    ContactRole.SELLER: "Vendeur",
    ContactRole.BUYER: "Acquéreur",
    ContactRole.TENANT: "Locataire",
    ContactRole.FORMER_TENANT: "Ancien locataire",
    ContactRole.SYNDIC: "Syndic",
    ContactRole.INSURER: "Assureur",
    ContactRole.BANK: "Banque",
    ContactRole.BROKER: "Courtier",
    ContactRole.AGENCY: "Agence",
    ContactRole.CONTRACTOR: "Artisan",
    ContactRole.DIAGNOSTICIAN: "Diagnostiqueur",
    ContactRole.PARKING_MANAGER: "Gestionnaire de parking",
    ContactRole.UTILITY: "Fournisseur d’énergie",
    ContactRole.FAMILY: "Famille",
    ContactRole.CANDIDATE: "Candidat",
    ContactRole.GUARANTOR: "Garant",
    ContactRole.OTHER: "Autre",
}

FORMER_LABELS = {
    ContactRole.NOTARY: "Ancien notaire",
    ContactRole.SELLER: "Ancien vendeur",
    ContactRole.BUYER: "Ancien acquéreur",
    ContactRole.TENANT: "Ancien locataire",
    ContactRole.FORMER_TENANT: "Ancien locataire",
    ContactRole.SYNDIC: "Ancien syndic",
    ContactRole.INSURER: "Ancien assureur",
    ContactRole.BANK: "Ancienne banque",
    ContactRole.BROKER: "Ancien courtier",
    ContactRole.AGENCY: "Ancienne agence",
    ContactRole.CONTRACTOR: "Ancien artisan",
    ContactRole.DIAGNOSTICIAN: "Ancien diagnostiqueur",
    ContactRole.PARKING_MANAGER: "Ancien gestionnaire de parking",
    ContactRole.UTILITY: "Ancien fournisseur d’énergie",
    ContactRole.FAMILY: "Famille (ancien lien)",
    ContactRole.CANDIDATE: "Ancien candidat",
    ContactRole.GUARANTOR: "Ancien garant",
    ContactRole.OTHER: "Autre (ancien)",
}

# Tenant roles follow the leases: « Locataire » / « Ancien locataire » are two roles already.
TOGGLABLE = frozenset(ROLE_LABELS) - {ContactRole.TENANT, ContactRole.FORMER_TENANT}


def is_former(association: ContactProperty, today: date | None = None) -> bool:
    if association.role == ContactRole.FORMER_TENANT or association.former:
        return True
    return association.end_date is not None and association.end_date < (today or date.today())


def role_label(association: ContactProperty) -> str:
    labels = FORMER_LABELS if is_former(association) else ROLE_LABELS
    return labels[association.role]


def current_first(rows: list, key=lambda row: row[0]) -> list:
    """Current roles before former ones, keeping the order otherwise."""
    return sorted(rows, key=lambda row: is_former(key(row)))
