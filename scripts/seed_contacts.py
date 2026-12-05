import argparse
import sys
import tomllib
from datetime import date
from pathlib import Path

from sqlmodel import Session, select

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db import engine, initialize_database
from app.models import (
    Contact,
    ContactAlias,
    ContactKind,
    ContactRole,
    LoanApplication,
    Property,
    Tenant,
    User,
)
from app.services.contacts import add_alias, create_contact, find_candidates, link_property
from app.services.text import normalize


def _find_property(session: Session, property_key: str) -> Property:
    key = normalize(property_key)
    matches = [
        property_
        for property_ in session.exec(select(Property)).all()
        if key in {normalize(property_.name), normalize(property_.address)}
    ]
    if len(matches) != 1:
        raise ValueError(
            f"La clé de bien « {property_key} » correspond à {len(matches)} bien(s); "
            "utilisez un nom ou une adresse unique."
        )
    return matches[0]


def _contact_for_entry(session: Session, entry: dict, owner_id: int | None) -> Contact:
    name = str(entry.get("name", "")).strip()
    kind = str(entry.get("kind", ""))
    candidates = find_candidates(session, name, None, None, user_id=owner_id)
    if len(candidates) > 1:
        raise ValueError(
            f"Le nom « {name} » correspond à plusieurs contacts; résolvez le doublon avant l’import."
        )
    if candidates:
        contact = candidates[0]
        if contact.kind != ContactKind(kind):
            raise ValueError(f"Le type du contact « {name} » ne correspond pas.")
    else:
        contact = create_contact(session, kind, name, created_by=owner_id)
    for alias in entry.get("aliases", []):
        add_alias(session, contact.id, str(alias))
    return contact


def _link_existing_tenants(
    session: Session, property_: Property, contact: Contact, entry_name: str
) -> set[ContactRole]:
    entry_norm = normalize(entry_name)
    aliases = session.exec(
        select(ContactAlias.alias_norm).where(ContactAlias.contact_id == contact.id)
    ).all()
    name_norms = {entry_norm, *aliases}
    tenants = session.exec(
        select(Tenant).where(Tenant.property_id == property_.id)
    ).all()
    roles: set[ContactRole] = set()
    for tenant in tenants:
        if normalize(tenant.name) not in name_norms:
            continue
        if tenant.contact_id not in (None, contact.id):
            raise ValueError(
                f"Le bail correspondant à « {entry_name} » est déjà lié à un autre contact."
            )
        tenant.contact_id = contact.id
        session.add(tenant)
        roles.add(
            ContactRole.TENANT
            if tenant.lease_end is None or tenant.lease_end >= date.today()
            else ContactRole.FORMER_TENANT
        )
    if roles:
        session.commit()
    return roles


def _resolve_owner(session: Session, user: str | None) -> int | None:
    """Contacts are private: they belong to the given user (name or id), else to
    the first user of the database."""
    users = session.exec(select(User).order_by(User.id)).all()
    if user:
        for candidate in users:
            if str(candidate.id) == user or normalize(candidate.name) == normalize(user):
                return candidate.id
        raise ValueError(f"Utilisateur « {user} » introuvable.")
    return users[0].id if users else None


def seed_contacts(input_path: Path, user: str | None = None) -> tuple[int, int]:
    with input_path.open("rb") as source:
        definition = tomllib.load(source)
    entries = definition.get("contacts")
    if not isinstance(entries, list):
        raise ValueError("Le fichier TOML doit contenir une liste [[contacts]].")
    created_count = 0
    linked_count = 0
    initialize_database(engine)
    with Session(engine) as session:
        owner_id = _resolve_owner(session, user)
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Chaque entrée de contact doit être une table TOML.")
            name = str(entry.get("name", "")).strip()
            if not name:
                raise ValueError("Chaque contact doit avoir un nom.")
            try:
                ContactKind(str(entry.get("kind", "")))
                role = ContactRole(str(entry.get("role", "other")))
            except ValueError as exc:
                raise ValueError(f"Type ou rôle invalide pour « {name} ».") from exc
            property_key = str(entry.get("property_key", "")).strip()
            if not property_key:
                raise ValueError(f"Le bien est obligatoire pour « {name} ».")
            aliases = entry.get("aliases", [])
            if not isinstance(aliases, list) or any(
                not str(alias).strip() or len(str(alias)) > 200 for alias in aliases
            ):
                raise ValueError(f"Les alias de « {name} » sont invalides.")
            property_ = _find_property(session, property_key)
            if role == ContactRole.BANK:
                accepted_names = {
                    normalize(name),
                    *(normalize(str(alias)) for alias in aliases),
                }
                applications = session.exec(
                    select(LoanApplication).where(
                        LoanApplication.property_id == property_.id
                    )
                ).all()
                if not any(
                    normalize(application.bank_name) in accepted_names
                    for application in applications
                ):
                    raise ValueError(
                        f"Aucune demande de prêt ne correspond à la banque « {name} » "
                        f"pour le bien « {property_key} »."
                    )
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Chaque entrée de contact doit être une table TOML.")
            name = str(entry.get("name", "")).strip()
            if not name:
                raise ValueError("Chaque contact doit avoir un nom.")
            contact_before = len(
                find_candidates(session, name, None, None, user_id=owner_id)
            )
            contact = _contact_for_entry(session, entry, owner_id)
            created_count += int(contact_before == 0)
            property_key = str(entry.get("property_key", "")).strip()
            if not property_key:
                continue
            property_ = _find_property(session, property_key)
            try:
                configured_role = ContactRole(str(entry.get("role", "other")))
            except ValueError as exc:
                raise ValueError(f"Rôle invalide pour « {name} ».") from exc
            roles = {configured_role}
            if configured_role in {ContactRole.TENANT, ContactRole.FORMER_TENANT}:
                observed = _link_existing_tenants(
                    session, property_, contact, name
                )
                if observed:
                    roles = observed
            for role in roles:
                link_property(session, contact.id, property_.id, role)
                linked_count += 1

            if configured_role == ContactRole.BANK:
                match_names = {
                    normalize(contact.display_name),
                    normalize(contact.organization_name or ""),
                }
                match_names.update(
                    normalize(alias)
                    for alias in entry.get("aliases", [])
                    if str(alias).strip()
                )
                applications = session.exec(
                    select(LoanApplication).where(
                        LoanApplication.property_id == property_.id
                    )
                ).all()
                matching_applications = [
                    application
                    for application in applications
                    if normalize(application.bank_name) in match_names
                ]
                for application in matching_applications:
                    if application.bank_contact_id not in (None, contact.id):
                        raise ValueError(
                            f"La demande « {application.bank_name} » est déjà liée à un autre contact."
                        )
                    application.bank_contact_id = contact.id
                    session.add(application)
                if matching_applications:
                    session.commit()
    return created_count, linked_count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Créer ou lier les contacts décrits dans un fichier TOML."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Fichier TOML à appliquer; aucun nom de fichier de document n’est importé.",
    )
    parser.add_argument(
        "--user",
        default=None,
        help="Nom ou identifiant de l’utilisateur propriétaire des contacts (par défaut : le premier).",
    )
    arguments = parser.parse_args()
    created, linked = seed_contacts(arguments.input, arguments.user)
    print(f"{created} contact(s) créé(s), {linked} rôle(s) lié(s) à un bien.")


if __name__ == "__main__":
    main()
