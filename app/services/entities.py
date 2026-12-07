"""Ownership entities: an SCI (à l’IR or à l’IS), an indivision… A property linked to one shows
the entity as landlord on every document, and finances can be filtered by entity.

Without an entity, the property belongs to the users personally, as before."""

from __future__ import annotations

import re

from sqlmodel import Session, select

from app.models import Entity, Property, PropertyMember
from app.services.identity import ENTITY_KINDS

KINDS = ENTITY_KINDS


def list_for_user(session: Session, user_id: int) -> list[Entity]:
    """The user's own entities, plus those owning a property they are a member of."""
    shared_ids = select(Property.entity_id).join(PropertyMember, PropertyMember.property_id == Property.id).where(
        PropertyMember.user_id == user_id, Property.entity_id.is_not(None))
    return list(session.exec(
        select(Entity).where((Entity.user_id == user_id) | Entity.id.in_(shared_ids)).order_by(Entity.name)
    ).all())


def get_for_user(session: Session, user_id: int, entity_id: int) -> Entity:
    entity = next((item for item in list_for_user(session, user_id) if item.id == entity_id), None)
    if entity is None:
        raise LookupError("Structure introuvable.")
    return entity


def parse_form(form) -> dict:
    name = str(form.get("name", "")).strip()[:150]
    if not name:
        raise ValueError("Indiquez le nom de la structure (ex. SCI Les Tilleuls).")
    kind = str(form.get("kind", "sci_ir"))
    if kind not in KINDS:
        raise ValueError("Choisissez un type de structure.")
    siren = re.sub(r"\s", "", str(form.get("siren", "")))
    if siren and not re.fullmatch(r"\d{9}", siren):
        raise ValueError("Le SIREN compte 9 chiffres.")
    address = "\n".join(line.strip() for line in str(form.get("address", "")).splitlines() if line.strip())[:300]
    return {"name": name, "kind": kind, "siren": siren or None, "address": address or None}


def save(session: Session, user_id: int, values: dict, entity: Entity | None = None) -> Entity:
    entity = entity or Entity(user_id=user_id)
    for key, value in values.items():
        setattr(entity, key, value)
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def delete(session: Session, entity: Entity) -> None:
    """The properties go back to personal ownership."""
    for property_ in session.exec(select(Property).where(Property.entity_id == entity.id)).all():
        property_.entity_id = None
        session.add(property_)
    session.delete(entity)
    session.commit()


def property_counts(session: Session, entity_ids: list[int]) -> dict[int, int]:
    if not entity_ids:
        return {}
    counts: dict[int, int] = {}
    for entity_id in session.exec(select(Property.entity_id).where(Property.entity_id.in_(entity_ids))).all():
        counts[entity_id] = counts.get(entity_id, 0) + 1
    return counts


def parse_choice(session: Session, user_id: int, raw) -> int | None:
    """The « Détenu par » select of the property forms: empty for personal ownership."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    if raw.isdigit() and any(item.id == int(raw) for item in list_for_user(session, user_id)):
        return int(raw)
    raise ValueError("Choisissez une structure valide.")


def filter_properties(properties: list[Property], entity: str | None) -> list[Property]:
    """``entity`` from the finances filter: "" all, "perso" personal ownership, else an id."""
    if not entity:
        return properties
    if entity == "perso":
        return [item for item in properties if not item.entity_id]
    return [item for item in properties if str(item.entity_id) == entity]
