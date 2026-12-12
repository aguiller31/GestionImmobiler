import json
import mimetypes
import re
import tempfile
import tomllib
import zipfile
from datetime import date, datetime

from app.timeutil import utcnow
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import func
from sqlmodel import Session, select

from app.inventory_enums import InventoryCategory
from app.services.formatting import euros, number_fr, plural
from app.models import (
    InventoryItem,
    InventoryRoom,
    KeyInfo,
    Listing,
    ListingOutcome,
    ListingPhoto,
    ListingPublication,
    ListingStatus,
    Photo,
    Property,
)
from app.services.photos import ROOM_ORDER, photo_derivative_path
from app.services.library import open_for_read
from app.services.tenancy import current_tenant, list_tenants
from app.services.text import normalize

_CONFIG_PATH = Path(__file__).parent.parent / "data" / "listing_platforms.toml"


def load_config() -> dict:
    with _CONFIG_PATH.open("rb") as source:
        return tomllib.load(source)


def platform_config(platform: str) -> dict:
    config = load_config()["platforms"].get(platform)
    if config is None:
        raise ValueError("Plateforme d’annonce inconnue.")
    return config


def listing_photos(session: Session, listing_id: int) -> list[Photo]:
    return list(
        session.exec(
            select(Photo)
            .join(ListingPhoto, ListingPhoto.photo_id == Photo.id)
            .where(
                ListingPhoto.listing_id == listing_id,
                Photo.trashed_at.is_(None),
            )
            .order_by(ListingPhoto.sort_order, ListingPhoto.id)
        ).all()
    )


def _photos_for_property(session: Session, property_id: int) -> list[Photo]:
    photos = list(
        session.exec(
            select(Photo)
            .where(
                Photo.property_id == property_id,
                Photo.trashed_at.is_(None),
            )
            .order_by(Photo.taken_at.desc().nullslast(), Photo.id)
        ).all()
    )
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(photo.room, []).append(photo)
    ordered = [photo for photo in photos if photo.is_cover]
    ordered.extend(
        photo
        for room in ROOM_ORDER
        for photo in grouped.get(room, [])
        if not photo.is_cover
    )
    ordered.extend(
        photo
        for room, room_photos in grouped.items()
        if room not in ROOM_ORDER
        for photo in room_photos
        if not photo.is_cover
    )
    return ordered


def _energy_values(key_infos: list[KeyInfo]) -> tuple[str | None, str | None]:
    energy = ges = None
    for info in key_infos:
        label = normalize(info.label)
        if label == "dpe" and energy is None:
            energy = info.value.strip() or None
        if label == "ges" and ges is None:
            ges = info.value.strip() or None
    return energy, ges


def create_from_property(
    session: Session, property_id: int, created_by: int | None = None
) -> Listing:
    property_ = session.get(Property, property_id)
    if property_ is None:
        raise LookupError("Bien introuvable.")
    tenant = current_tenant(list_tenants(session, property_id))
    key_infos = list(
        session.exec(select(KeyInfo).where(KeyInfo.property_id == property_id)).all()
    )
    energy_class, ges_class = _energy_values(key_infos)
    title_limit = platform_config("leboncoin")["title_max_length"]
    listing = Listing(
        property_id=property_id,
        name=f"Annonce {property_.name}",
        title=property_.name[:title_limit],
        rent_cents=tenant.rent_cents if tenant else None,
        charges_cents=tenant.charges_cents if tenant else None,
        deposit_cents=tenant.deposit_cents if tenant else None,
        furnished=bool(property_.is_furnished),
        surface_m2=property_.surface_m2,
        floor=property_.floor,
        public_location=property_.address,
        energy_class=energy_class,
        ges_class=ges_class,
        created_by=created_by,
    )
    session.add(listing)
    session.flush()
    for order, photo in enumerate(_photos_for_property(session, property_id)):
        session.add(ListingPhoto(listing_id=listing.id, photo_id=photo.id, sort_order=order))
    session.flush()
    listing.description = description_from_template(session, listing)
    session.add(listing)
    session.commit()
    session.refresh(listing)
    return listing


def description_from_template(session: Session, listing: Listing) -> str:
    template = load_config()["template"]["description"]
    size = [
        f"{number_fr(listing.surface_m2)} m²" if listing.surface_m2 else "",
        plural(listing.rooms_count, "pièce") if listing.rooms_count else "",
        plural(listing.bedrooms_count, "chambre") if listing.bedrooms_count else "",
    ]
    values = {
        "title": listing.title or "",
        "size_line": " · ".join(part for part in size if part),
        "rent_line": "",
        "deposit_line": f"Dépôt de garantie : {_money(listing.deposit_cents)} €" if listing.deposit_cents else "",
        "available_line": f"Disponible le {listing.available_from.strftime('%d/%m/%Y')}."
        if listing.available_from else "",
        "surface_m2": number_fr(listing.surface_m2) if listing.surface_m2 is not None else "",
        "rooms_count": _display_value(listing.rooms_count),
        "bedrooms_count": _display_value(listing.bedrooms_count),
        "public_location": listing.public_location or "",
        "rent": _money(listing.rent_cents),
        "charges_line": (
            f" + { _money(listing.charges_cents) } € de charges"
            if listing.charges_cents is not None and not listing.charges_included
            else ""
        ),
        "deposit": _money(listing.deposit_cents),
        "available_from": listing.available_from.strftime("%d/%m/%Y")
        if listing.available_from
        else "",
        "furniture_list": furniture_text(session, listing.property_id)
        if listing.furnished
        else "",
    }
    if listing.rent_cents:
        values["rent_line"] = f"Loyer : {values['rent']} €{values['charges_line']}"
    text = re.sub(
        r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}",
        lambda match: values.get(match.group(1), match.group(0)),
        template,
    )
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def furniture_text(session: Session, property_id: int) -> str:
    rows = session.exec(
        select(InventoryRoom.name, InventoryItem.label, InventoryItem.quantity)
        .join(InventoryItem, InventoryItem.room_id == InventoryRoom.id)
        .where(
            InventoryRoom.property_id == property_id,
            InventoryItem.property_id == property_id,
            InventoryItem.is_active.is_(True),
            InventoryItem.category == InventoryCategory.FURNITURE,
        )
        .order_by(InventoryRoom.sort_order, InventoryItem.sort_order, InventoryItem.id)
    ).all()
    if not rows:
        return ""
    grouped: dict[str, list[str]] = {}
    for room, label, quantity in rows:
        grouped.setdefault(room, []).append(
            f"{label} (x{quantity})" if quantity != 1 else label
        )
    return "Mobilier :\n" + "\n".join(
        f"{room} : {', '.join(items)}" for room, items in grouped.items()
    )


def duplicate(session: Session, listing_id: int, created_by: int | None = None) -> Listing:
    source = session.get(Listing, listing_id)
    if source is None:
        raise LookupError("Annonce introuvable.")
    copy = Listing(
        property_id=source.property_id,
        platform=source.platform,
        name=f"{source.name} (copie)"[:150],
        title=source.title,
        description=source.description,
        rent_cents=source.rent_cents,
        charges_cents=source.charges_cents,
        charges_included=source.charges_included,
        deposit_cents=source.deposit_cents,
        agency_fees_cents=source.agency_fees_cents,
        furnished=source.furnished,
        surface_m2=source.surface_m2,
        rooms_count=source.rooms_count,
        bedrooms_count=source.bedrooms_count,
        floor=source.floor,
        energy_class=source.energy_class,
        ges_class=source.ges_class,
        available_from=source.available_from,
        public_location=source.public_location,
        attributes=source.attributes,
        based_on_id=source.id,
        notes=source.notes,
        created_by=created_by,
    )
    session.add(copy)
    session.flush()
    for photo_link in session.exec(
        select(ListingPhoto)
        .where(ListingPhoto.listing_id == source.id)
        .order_by(ListingPhoto.sort_order)
    ).all():
        session.add(
            ListingPhoto(
                listing_id=copy.id,
                photo_id=photo_link.photo_id,
                sort_order=photo_link.sort_order,
            )
        )
    session.commit()
    session.refresh(copy)
    return copy


def readiness(session: Session, listing: Listing) -> dict:
    config = platform_config(listing.platform)
    photo_count = session.exec(
        select(ListingPhoto.id).where(ListingPhoto.listing_id == listing.id)
    ).all()
    checks = [
        ("Titre dans la limite", bool(listing.title.strip()) and len(listing.title) <= config["title_max_length"]),
        ("Description dans la limite", bool(listing.description.strip()) and len(listing.description) <= config["description_max_length"]),
        ("Loyer renseigné", listing.rent_cents is not None),
        (
            f"Au moins {plural(config.get('minimum_photos', 1), 'photo')}",
            len(photo_count) >= config.get("minimum_photos", 1),
        ),
        ("Classe énergie renseignée", bool(listing.energy_class)),
        ("Date de disponibilité renseignée", listing.available_from is not None),
    ]
    warnings = []
    if len(listing.title) > config["title_max_length"]:
        warnings.append(f"Titre : {len(listing.title)}/{config['title_max_length']} caractères.")
    if len(listing.description) > config["description_max_length"]:
        warnings.append(f"Description : {len(listing.description)}/{config['description_max_length']} caractères.")
    if len(photo_count) > config["max_photos"]:
        warnings.append(f"{len(photo_count)} photos sélectionnées, limite configurée : {config['max_photos']}.")
    return {"checks": checks, "warnings": warnings, "photo_count": len(photo_count), "limits": config}


def set_photos(session: Session, listing: Listing, photo_ids: list[int]) -> None:
    if len(photo_ids) > 200 or len(set(photo_ids)) != len(photo_ids):
        raise ValueError("La sélection de photos est invalide.")
    photos = list(
        session.exec(
            select(Photo).where(
                Photo.property_id == listing.property_id,
                Photo.id.in_(photo_ids),
                Photo.trashed_at.is_(None),
            )
        ).all()
    ) if photo_ids else []
    if len(photos) != len(photo_ids):
        raise ValueError("Une photo sélectionnée n’appartient pas à ce bien.")
    for link in session.exec(
        select(ListingPhoto).where(ListingPhoto.listing_id == listing.id)
    ).all():
        session.delete(link)
    session.flush()
    for order, photo_id in enumerate(photo_ids):
        session.add(ListingPhoto(listing_id=listing.id, photo_id=photo_id, sort_order=order))
    session.commit()


def mark_online(
    session: Session, listing: Listing, published_on: date, external_url: str | None = None
) -> ListingPublication:
    if listing.rent_cents is None:
        raise ValueError("Renseignez le loyer avant de marquer l’annonce en ligne.")
    if external_url:
        parsed_url = urlsplit(external_url)
        if (
            len(external_url) > 1000
            or parsed_url.scheme not in {"http", "https"}
            or not parsed_url.netloc
        ):
            raise ValueError("L’URL externe doit être une adresse http:// ou https:// valide.")
    publication = ListingPublication(
        listing_id=listing.id,
        published_on=published_on,
        external_url=external_url or None,
        rent_cents_at_publication=listing.rent_cents,
    )
    listing.status = ListingStatus.ONLINE
    session.add(publication)
    session.add(listing)
    session.commit()
    session.refresh(publication)
    return publication


def close_listing(
    session: Session,
    listing: Listing,
    ended_on: date,
    outcome: ListingOutcome,
    contacts_count: int | None = None,
    notes: str | None = None,
) -> None:
    if contacts_count is not None and not 0 <= contacts_count <= 1_000_000:
        raise ValueError("Le nombre de contacts doit être compris entre 0 et 1 000 000.")
    if notes and len(notes) > 10_000:
        raise ValueError("Les notes ne peuvent pas dépasser 10 000 caractères.")
    publication = session.exec(
        select(ListingPublication)
        .where(ListingPublication.listing_id == listing.id, ListingPublication.ended_on.is_(None))
        .order_by(ListingPublication.published_on.desc(), ListingPublication.id.desc())
    ).first()
    if publication is not None:
        if ended_on < publication.published_on:
            raise ValueError("La date de fin ne peut pas précéder la publication.")
        publication.ended_on = ended_on
        publication.outcome = outcome
        publication.contacts_count = contacts_count
        publication.notes = (notes or "").strip() or None
        session.add(publication)
    listing.status = ListingStatus.CLOSED
    session.add(listing)
    session.commit()


def publication_history(session: Session, listing_id: int) -> list[ListingPublication]:
    return list(
        session.exec(
            select(ListingPublication)
            .where(ListingPublication.listing_id == listing_id)
            .order_by(ListingPublication.published_on.desc(), ListingPublication.id.desc())
        ).all()
    )


def create_photo_zip(
    session: Session,
    listing: Listing,
    data_dir: Path,
    originals: bool = False,
    library_root: Path | None = None,
) -> Path:
    photos = listing_photos(session, listing.id)
    if not photos:
        raise ValueError("Cette annonce ne contient aucune photo.")
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", suffix=".zip", prefix="annonce-", dir=data_dir, delete=False) as temporary:
        archive_path = Path(temporary.name)
    try:
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for index, photo in enumerate(photos, 1):
                extension = ".jpg" if not originals else (mimetypes.guess_extension(photo.mime) or ".img")
                with archive.open(f"{index:02}{extension}", "w") as member:
                    if originals:
                        source_context = open_for_read(photo, library_root)
                    else:
                        source_path = photo_derivative_path(
                            data_dir, photo.sha256, "display"
                        )
                        if not source_path.is_file():
                            raise FileNotFoundError(
                                f"Fichier photo manquant : {source_path.name}"
                            )
                        source_context = source_path.open("rb")
                    with source_context as source:
                        while chunk := source.read(64 * 1024):
                            member.write(chunk)
        return archive_path
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise


def _money(cents: int | None) -> str:
    return "" if cents is None else euros(cents)


def _display_value(value: object) -> str:
    return "" if value is None else str(value)


def update_listing(session: Session, listing: Listing, values: dict) -> None:
    for key, value in values.items():
        setattr(listing, key, value)
    try:
        attributes = json.loads(listing.attributes or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError("Les critères complémentaires ne sont pas un JSON valide.") from exc
    if not isinstance(attributes, dict) or len(attributes) > 30:
        raise ValueError("Les critères complémentaires sont invalides.")
    listing.attributes = json.dumps(attributes, ensure_ascii=False)
    listing.updated_at = utcnow()
    session.add(listing)
    session.commit()


def property_listing_cards(session: Session, property_id: int) -> list[dict]:
    rows = session.exec(
        select(Listing, func.count(ListingPhoto.id))
        .outerjoin(ListingPhoto, ListingPhoto.listing_id == Listing.id)
        .where(Listing.property_id == property_id)
        .group_by(Listing.id)
        .order_by(Listing.updated_at.desc(), Listing.id.desc())
    ).all()
    listings = [listing for listing, _count in rows]
    ids = [listing.id for listing in listings]
    active_publications = session.exec(
        select(ListingPublication)
        .where(
            ListingPublication.listing_id.in_(ids),
            ListingPublication.ended_on.is_(None),
        )
        .order_by(ListingPublication.published_on.desc(), ListingPublication.id.desc())
    ).all()
    latest = {}
    for publication in active_publications:
        latest.setdefault(publication.listing_id, publication)
    return [
        {
            "listing": listing,
            "photo_count": count,
            "days_online": (
                (date.today() - latest[listing.id].published_on).days
                if listing.id in latest
                else None
            ),
        }
        for listing, count in rows
    ]
