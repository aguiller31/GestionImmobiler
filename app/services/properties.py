from datetime import date
from decimal import Decimal, InvalidOperation
from math import isfinite

from sqlmodel import Session, select

from app.models import (
    MemberRole,
    Property,
    PropertyKind,
    PropertyMember,
    User,
)


def get_property_for_member(
    session: Session, property_id: int, user_id: int
) -> Property:
    property_ = session.exec(
        select(Property)
        .join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(Property.id == property_id, PropertyMember.user_id == user_id)
    ).first()
    if property_ is None:
        raise LookupError("Bien introuvable")
    return property_


def list_user_properties(session: Session, user_id: int) -> list[Property]:
    return list(
        session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(PropertyMember.user_id == user_id)
            .order_by(Property.archived, Property.name)
        ).all()
    )


def list_user_apartments(session: Session, user_id: int) -> list[Property]:
    return list(
        session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(
                PropertyMember.user_id == user_id,
                Property.kind == PropertyKind.APARTMENT,
            )
            .order_by(Property.name)
        ).all()
    )


def list_related_properties(
    session: Session, property_: Property, user_id: int
) -> list[Property]:
    if property_.kind == PropertyKind.PARKING and property_.parent_id is not None:
        parent = session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(
                Property.id == property_.parent_id,
                PropertyMember.user_id == user_id,
            )
        ).first()
        return [parent] if parent is not None else []
    if property_.kind == PropertyKind.APARTMENT:
        return list(
            session.exec(
                select(Property)
                .join(PropertyMember, PropertyMember.property_id == Property.id)
                .where(
                    Property.parent_id == property_.id,
                    Property.kind == PropertyKind.PARKING,
                    PropertyMember.user_id == user_id,
                )
                .order_by(Property.name)
            ).all()
        )
    return []


def property_form_values(property_: Property | None = None) -> dict[str, str]:
    if property_ is None:
        return {
            "kind": PropertyKind.APARTMENT.value,
            "name": "",
            "address": "",
            "lot": "",
            "surface_m2": "",
            "floor": "",
            "purchase_price": "",
            "notary_fees": "",
            "purchase_date": "",
            "notes": "",
            "parent_id": "",
            "archived": "",
            "is_furnished": "",
            "enclosed": "",
            "rent_reference": "",
            "rent_reference_max": "",
            "entity_id": "",
        }
    return {
        "kind": property_.kind.value,
        "name": property_.name,
        "address": property_.address,
        "lot": property_.lot or "",
        "surface_m2": str(property_.surface_m2 or ""),
        "floor": property_.floor or "",
        "purchase_price": (
            f"{Decimal(property_.purchase_price_cents) / 100:.2f}"
            if property_.purchase_price_cents is not None
            else ""
        ),
        "notary_fees": notary_fees_text(property_),
        "purchase_date": property_.purchase_date.isoformat()
        if property_.purchase_date
        else "",
        "notes": property_.notes or "",
        "parent_id": str(property_.parent_id or ""),
        "archived": "on" if property_.archived else "",
        "is_furnished": "on" if property_.is_furnished else "",
        "enclosed": "on" if property_.enclosed else "",
        "rent_reference": _cents_text(property_.rent_reference_cents),
        "rent_reference_max": _cents_text(property_.rent_reference_max_cents),
        "entity_id": str(property_.entity_id or ""),
    }


def _cents_text(cents: int | None) -> str:
    return "" if cents is None else f"{cents // 100},{cents % 100:02d}"


def _rent_per_m2(form, key: str, label: str) -> int | None:
    from app.services.charges import parse_amount

    raw = str(form.get(key, "")).strip()
    if not raw:
        return None
    cents = parse_amount(raw, label)
    if not 0 < cents <= 20_000:
        raise ValueError(f"{label} : indiquez un loyer mensuel par m² (ex. 21,40).")
    return cents


def features(property_: Property) -> dict[str, bool]:
    """What a page offers for this kind of property: a parking space that is not a closed box
    has no inventory, no check-in report and no short-term rental."""
    kind = getattr(property_.kind, "value", property_.kind)
    open_parking = kind == "parking" and not getattr(property_, "enclosed", False)
    return {
        "inventory": not open_parking,
        "inspections": not open_parking,
        "bookings": kind in ("apartment", "other"),
        "access_first": kind in ("parking", "cellar"),
    }


def parse_property_form(form, user: User, session: Session) -> dict[str, object]:
    try:
        kind = PropertyKind(str(form.get("kind", "")))
    except ValueError as exc:
        raise ValueError("Choisissez un type de bien valide.") from exc
    name = str(form.get("name", "")).strip()
    address = str(form.get("address", "")).strip()
    if not name or not address:
        raise ValueError("Le nom et l’adresse sont obligatoires.")
    if len(name) > 150 or len(address) > 300:
        raise ValueError("Le nom ou l’adresse dépasse la longueur maximale.")

    surface_text = str(form.get("surface_m2", "")).strip()
    try:
        surface = float(surface_text) if surface_text else None
    except ValueError as exc:
        raise ValueError("La surface doit être un nombre.") from exc
    if surface is not None and (not isfinite(surface) or surface < 0):
        raise ValueError("La surface doit être un nombre positif.")

    price_text = str(form.get("purchase_price", "")).strip()
    try:
        price_decimal = Decimal(price_text.replace(",", ".")) if price_text else None
        if price_decimal is not None and (
            not price_decimal.is_finite() or price_decimal < 0
        ):
            raise ValueError
        price_cents = (
            int((price_decimal * 100).quantize(Decimal("1")))
            if price_decimal is not None
            else None
        )
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Le prix d’achat doit être un montant positif valide.") from exc

    fees = parse_notary_fees(form.get("notary_fees")) if "notary_fees" in form else None

    purchase_date_text = str(form.get("purchase_date", "")).strip()
    try:
        purchase_date = date.fromisoformat(purchase_date_text) if purchase_date_text else None
    except ValueError as exc:
        raise ValueError("La date d’achat est invalide.") from exc

    parent_text = str(form.get("parent_id", "")).strip()
    try:
        parent_id = int(parent_text) if parent_text else None
    except ValueError as exc:
        raise ValueError("Le bien lié est invalide.") from exc
    if parent_id is not None:
        if kind != PropertyKind.PARKING:
            raise ValueError("Seule une place de parking peut être liée à un appartement.")
        parent = session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(
                Property.id == parent_id,
                Property.kind == PropertyKind.APARTMENT,
                PropertyMember.user_id == user.id,
            )
        ).first()
        if parent is None:
            raise ValueError("L’appartement lié doit vous être accessible.")

    lot = str(form.get("lot", "")).strip() or None
    floor = str(form.get("floor", "")).strip() or None
    if lot is not None and len(lot) > 100:
        raise ValueError("Le numéro de lot ne peut pas dépasser 100 caractères.")
    if floor is not None and len(floor) > 50:
        raise ValueError("L’étage ne peut pas dépasser 50 caractères.")
    if price_cents is not None and price_cents > 9_223_372_036_854_775_807:
        raise ValueError("Le prix d’achat est trop élevé.")

    reference = _rent_per_m2(form, "rent_reference", "Loyer de référence")
    reference_max = _rent_per_m2(form, "rent_reference_max", "Loyer de référence majoré")
    if reference and reference_max and reference_max < reference:
        raise ValueError("Le loyer de référence majoré doit être supérieur au loyer de référence.")

    from app.services.entities import parse_choice

    entity = {"entity_id": parse_choice(session, user.id, form.get("entity_id"))} if "entity_id" in form else {}

    return {
        "kind": kind,
        "name": name,
        "address": address,
        "lot": lot,
        "surface_m2": surface,
        "floor": floor,
        "purchase_price_cents": price_cents,
        **({"notary_fees_cents": fees[0], "notary_fees_bp": fees[1]} if fees is not None else {}),
        "purchase_date": purchase_date,
        "notes": str(form.get("notes", "")).strip() or None,
        "parent_id": parent_id,
        "archived": form.get("archived") == "on",
        "is_furnished": form.get("is_furnished") == "on",
        "enclosed": kind == PropertyKind.PARKING and form.get("enclosed") == "on",
        "rent_reference_cents": reference,
        "rent_reference_max_cents": reference_max,
        "rename_library_dir": form.get("rename_library_dir") == "on",
        **entity,
    }


NOTARY_FEES_MAX_BP = 2000  # 20 %: above, the amount was surely typed as a percentage by mistake


def parse_notary_fees(raw) -> tuple[int | None, int | None]:
    """« 7,5 % » → (None, 750); « 15 000 » or « 15000,50 » → (1500000 / 1500050, None); empty →
    (None, None)."""
    text = "".join(str(raw or "").split()).replace("€", "").replace(",", ".")
    if not text:
        return None, None
    percent = text.endswith("%")
    try:
        value = Decimal(text.rstrip("%"))
        if not value.is_finite() or value < 0:
            raise ValueError
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Les frais de notaire s’écrivent en euros (15 000) ou en pourcentage du prix (7,5 %).") from exc
    if percent:
        bp = int((value * 100).quantize(Decimal("1")))
        if bp > NOTARY_FEES_MAX_BP:
            raise ValueError("Les frais de notaire dépassent 20 % du prix : vérifiez le pourcentage.")
        return None, bp
    return int((value * 100).quantize(Decimal("1"))), None


def notary_fees(property_) -> int | None:
    """The fees in cents: the amount typed, or the percentage of the purchase price."""
    if property_.notary_fees_cents is not None:
        return property_.notary_fees_cents
    if property_.notary_fees_bp is not None and property_.purchase_price_cents:
        return property_.purchase_price_cents * property_.notary_fees_bp // 10_000
    return None


def acquisition_cost(property_) -> int | None:
    """Price plus notary fees: the base of the yields and of the LMNP depreciation."""
    if not property_.purchase_price_cents:
        return None
    return property_.purchase_price_cents + (notary_fees(property_) or 0)


def notary_fees_text(property_) -> str:
    if property_.notary_fees_bp is not None:
        from app.services.deductibility import percent_text

        return percent_text(property_.notary_fees_bp)
    if property_.notary_fees_cents is not None:
        return f"{Decimal(property_.notary_fees_cents) / 100:.2f}".replace(".", ",")
    return ""


def create_property(
    session: Session, user_id: int, values: dict[str, object]
) -> Property:
    from app.services.library import allocate_property_directory

    values = dict(values)
    values.pop("rename_library_dir", None)
    existing_library_dirs = {
        item
        for item in session.exec(select(Property.library_dir)).all()
        if item
    }
    library_dir = allocate_property_directory(
        str(values["name"]), reserved_names=existing_library_dirs
    )
    property_ = Property(**values, library_dir=library_dir)
    session.add(property_)
    session.flush()
    session.add(
        PropertyMember(
            user_id=user_id,
            property_id=property_.id,
            role=MemberRole.OWNER,
        )
    )
    from app.services.folders import apply_template

    apply_template(session, property_)
    session.commit()
    session.refresh(property_)
    return property_


def update_property(
    session: Session, property_: Property, values: dict[str, object]
) -> Property:
    rename_library = bool(values.pop("rename_library_dir", False))
    if rename_library:
        from app.services.library import rename_property_dir

        rename_property_dir(session, property_, str(values.get("name", property_.name)))
    for field, value in values.items():
        setattr(property_, field, value)
    session.add(property_)
    session.commit()
    return property_
