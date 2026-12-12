"""Searches of the documents saved on a contact (« recherches enregistrées »).

A rule holds the search of the page of all documents (property, folder with its subfolders,
words, category, tag, name, file type, dates). Saving it links the documents it finds; afterwards
each document added or changed (upload, library scan, edit, suggestion applied, move, tag) is
checked against the rules of the users of its property, and linked to the contact when it
matches. Links are only added, never removed.
"""

from __future__ import annotations

import json
import logging

from sqlmodel import Session, select

from app.models import (
    Contact,
    ContactDocumentRule,
    ContactRole,
    Document,
    Folder,
    Property,
    PropertyMember,
)

logger = logging.getLogger(__name__)

FIELDS = ("property_id", "folder", "search", "category", "tag", "name", "file_type", "date_from", "date_to")
MAX_RULES = 20  # per contact


def _property_ids(session: Session, user_id: int) -> list[int]:
    return list(session.exec(select(PropertyMember.property_id).where(PropertyMember.user_id == user_id)).all())


def clean(form) -> dict[str, str]:
    """The non-empty fields of the search; ValueError when there is none or one is malformed."""
    values = {key: str(form.get(key, "") or "").strip()[:100] for key in FIELDS}
    values = {key: value for key, value in values.items() if value}
    if not values:
        raise ValueError("Choisissez au moins un critère de recherche.")
    for key in ("property_id", "folder"):
        if key in values and not values[key].isdigit():
            raise ValueError("Bien invalide." if key == "property_id" else "Dossier invalide.")
    return values


def matching_ids(session: Session, user_id: int, filters: dict, document_ids: list[int] | None = None) -> list[int]:
    """Ids of the documents of the user's properties the search finds (among ``document_ids`` when
    given). ValueError or LookupError when the search no longer makes sense (folder deleted…)."""
    from app.services.documents import ColumnFilters, _user_documents_query, folder_with_subfolders  # noqa: PLC0415

    property_ids = _property_ids(session, user_id)
    folder_ids = None
    if filters.get("folder"):
        _property, folder_ids = folder_with_subfolders(session, int(filters["folder"]), property_ids)
    query = _user_documents_query(
        property_ids,
        property_id=int(filters["property_id"]) if filters.get("property_id") else None,
        category=filters.get("category", ""), search=filters.get("search", ""), tag=filters.get("tag", ""),
        column_filters=ColumnFilters.from_query(filters), folder_ids=folder_ids)
    if query is None:
        return []
    if document_ids is not None:
        query = query.where(Document.id.in_(document_ids))
    from app.services.documents import SELECT_ALL_LIMIT  # noqa: PLC0415

    return list(session.execute(
        query.with_only_columns(Document.id).order_by(Document.id).limit(SELECT_ALL_LIMIT)).scalars().all())


def link_found(session: Session, contact_id: int, document_ids: list[int], role: ContactRole | None) -> int:
    """Link the documents found and the contact to their properties. Returns how many documents."""
    from app.services.contacts import link_documents, link_property  # noqa: PLC0415

    if not document_ids:
        return 0
    count = link_documents(session, contact_id, document_ids, role=role)
    for property_id in session.exec(
            select(Document.property_id).where(Document.id.in_(document_ids)).distinct()).all():
        link_property(session, contact_id, property_id, role or ContactRole.OTHER)
    return count


def add(session: Session, contact: Contact, user_id: int, filters: dict, role: ContactRole | None) -> ContactDocumentRule:
    """Save the search on the contact (the same search twice is kept once)."""
    rules = for_contact(session, contact.id, user_id)
    stored = json.dumps(filters, ensure_ascii=False, sort_keys=True)
    for rule in rules:
        if rule.filters == stored and (rule.role or None) == (role.value if role else None):
            return rule
    if len(rules) >= MAX_RULES:
        raise ValueError(f"{MAX_RULES} recherches enregistrées au plus par contact.")
    rule = ContactDocumentRule(contact_id=contact.id, user_id=user_id, filters=stored,
                               role=role.value if role else None)
    session.add(rule)
    session.commit()
    session.refresh(rule)
    return rule


def for_contact(session: Session, contact_id: int, user_id: int) -> list[ContactDocumentRule]:
    return list(session.exec(select(ContactDocumentRule).where(
        ContactDocumentRule.contact_id == contact_id, ContactDocumentRule.user_id == user_id)
        .order_by(ContactDocumentRule.id)).all())


def filters_of(rule: ContactDocumentRule) -> dict:
    try:
        value = json.loads(rule.filters or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def describe(session: Session, rule: ContactDocumentRule) -> str:
    """The search in words: « bien Studio, dossier Travaux, « facture », catégorie Assurance »."""
    from app.services.documents import FILE_TYPES  # noqa: PLC0415

    filters = filters_of(rule)
    parts = []
    if filters.get("property_id"):
        property_ = session.get(Property, int(filters["property_id"]))
        parts.append(f"bien {property_.name if property_ else '(supprimé)'}")
    if filters.get("folder"):
        folder = session.get(Folder, int(filters["folder"]))
        parts.append(f"dossier {folder.name if folder else '(supprimé)'}")
    if filters.get("search"):
        parts.append(f"« {filters['search']} »")
    if filters.get("category"):
        parts.append(f"catégorie {filters['category']}")
    if filters.get("tag"):
        parts.append(f"tag {filters['tag']}")
    if filters.get("name"):
        parts.append(f"nom contenant « {filters['name']} »")
    if filters.get("file_type"):
        parts.append(FILE_TYPES.get(filters["file_type"], filters["file_type"]))
    if filters.get("date_from") or filters.get("date_to"):
        def date_fr(value: str) -> str:
            parts = value.split("-")
            return "/".join(reversed(parts)) if len(parts) == 3 else value

        start = filters.get("date_from")
        end = filters.get("date_to")
        parts.append(" ".join(item for item in (
            f"du {date_fr(start)}" if start else "", f"au {date_fr(end)}" if end else "") if item))
    return ", ".join(parts)


def query_string(rule: ContactDocumentRule) -> str:
    """The rule as the address of the page of all documents (« Voir ces documents »)."""
    from urllib.parse import urlencode  # noqa: PLC0415

    return urlencode(filters_of(rule))


def delete(session: Session, contact_id: int, user_id: int, rule_id: int) -> None:
    rule = session.get(ContactDocumentRule, rule_id)
    if rule is None or rule.contact_id != contact_id or rule.user_id != user_id:
        raise LookupError("Recherche introuvable.")
    session.delete(rule)
    session.commit()


def apply(session: Session, documents: list[Document]) -> int:
    """Link these documents (just added or changed) to the contacts whose saved searches find
    them. One query for the rules, one per rule. Never raises: a rule that fails is skipped."""
    property_ids = {document.property_id for document in documents if document.id is not None}
    if not property_ids:
        return 0
    rules = session.exec(
        select(ContactDocumentRule)
        .join(PropertyMember, PropertyMember.user_id == ContactDocumentRule.user_id)
        .where(PropertyMember.property_id.in_(property_ids))
        .distinct()
    ).all()
    linked = 0
    ids = [document.id for document in documents if document.id is not None]
    for rule in rules:
        try:
            found = matching_ids(session, rule.user_id, filters_of(rule), ids)
            role = ContactRole(rule.role) if rule.role else None
            linked += link_found(session, rule.contact_id, found, role)
        except (ValueError, LookupError):
            logger.info("contact rule %s skipped: its search no longer applies", rule.id)
        except Exception:  # noqa: BLE001 — linking must never stop an upload or an edit
            session.rollback()
            logger.exception("contact rule %s failed", rule.id)
    return linked


def apply_safely(session: Session, documents: list[Document]) -> None:
    try:
        apply(session, documents)
    except Exception:  # noqa: BLE001
        session.rollback()
        logger.exception("contact rules could not be applied")

