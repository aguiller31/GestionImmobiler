"""Quick search behind the Ctrl+K palette: pages, properties, contacts and documents.

A few bounded queries whatever the data size (properties, contacts, one page of documents);
matching ignores case and accents, like the contacts list.
"""

from dataclasses import dataclass

from sqlmodel import Session

from app.models import User
from app.services.contacts import list_visible_contacts
from app.services.documents import list_user_documents
from app.services.properties import list_user_properties
from app.services.text import normalize

PER_GROUP = 6

# (label, address, extra words): the pages anyone can reach from the menu, plus common actions.
PAGES = (
    ("Mes biens", "/", "accueil tableau de bord"),
    ("Documents", "/documents", "fichiers"),
    ("Agenda", "/agenda", "échéances tâches calendrier"),
    ("Finances", "/finances", "bilan loyers dépenses déclaration"),
    ("Contacts", "/contacts", "personnes artisans syndic agence"),
    ("Courriers", "/letters", "lettres refus acceptation congé"),
    ("Ajouter un bien", "/properties/new", "nouveau créer logement"),
    ("Ajouter un contact", "/contacts#new-contact", "nouveau créer personne"),
    ("Importer des fichiers", "/share", "envoyer téléverser"),
    ("Importer des données", "/imports", "json csv"),
    ("Mes réglages", "/settings/account", "profil signature e-mail notifications"),
    ("Sécurité", "/settings/security", "mot de passe passkey connexion"),
    ("Sauvegardes et export", "/settings/backups", "backup restaurer"),
    ("État du service", "/status", "santé version"),
)


@dataclass(frozen=True)
class Hit:
    label: str
    href: str
    detail: str = ""


def _matches(words: list[str], *values: str | None) -> bool:
    text = normalize(" ".join(value or "" for value in values))
    return all(word in text for word in words)


def search(session: Session, user: User, query: str) -> dict[str, list[Hit]]:
    """Results grouped as {"pages", "properties", "contacts", "documents"}; empty groups kept."""
    words = normalize(query).split()
    groups: dict[str, list[Hit]] = {"pages": [], "properties": [], "contacts": [], "documents": []}
    if not words:
        return groups
    groups["pages"] = [Hit(label, href) for label, href, extra in PAGES if _matches(words, label, extra)][
        :PER_GROUP
    ]
    properties = list_user_properties(session, user.id)
    groups["properties"] = [
        Hit(item.name, f"/properties/{item.id}", item.address or "")
        for item in properties
        if _matches(words, item.name, item.address)
    ][:PER_GROUP]
    groups["contacts"] = [
        Hit(item.display_name, f"/contacts/{item.id}", item.phone or item.email or "")
        for item in list_visible_contacts(session, user.id)
        if _matches(words, item.display_name, item.email, item.phone, item.organization_name)
    ][:PER_GROUP]
    documents, _total = list_user_documents(
        session, [item.id for item in properties], search=query.strip(), sort="date_desc", page_size=PER_GROUP
    )
    groups["documents"] = [
        Hit(document.display_name, f"/properties/{document.property_id}/documents/{document.id}/preview", name)
        for document, name in documents
    ]
    return groups
