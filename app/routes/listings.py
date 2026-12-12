import json
import mimetypes
from datetime import date
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select
from starlette.background import BackgroundTask
from starlette.templating import Jinja2Templates

from app.config import settings
from app.db import get_session
from app.models import (
    Listing,
    ListingOutcome,
    ListingPhoto,
    Photo,
    User,
)
from app.services.listings import (
    close_listing,
    create_from_property,
    create_photo_zip,
    duplicate,
    furniture_text,
    listing_photos,
    load_config,
    mark_online,
    platform_config,
    publication_history,
    readiness,
    set_photos,
    update_listing,
)
from app.services.formatting import euros, number_fr
from app.services.photos import photo_derivative_path
from app.services.library import open_for_read, stream_file
from app.services.properties import get_property_for_member
from app.services.users import list_users
from app.services.formatting import register_filters

APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
router = APIRouter()


def _member_context(request: Request, session: Session, property_id: int):
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    user = session.get(User, int(raw_id))
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    try:
        property_ = get_property_for_member(session, property_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return user, property_


def _listing(session: Session, property_id: int, listing_id: int) -> Listing:
    listing = session.get(Listing, listing_id)
    if listing is None or listing.property_id != property_id:
        raise HTTPException(status_code=404, detail="Annonce introuvable.")
    return listing


def _render(request: Request, name: str, session: Session, **context):
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={
            **context,
            "users": list_users(session),
            "current_user": session.get(User, int(request.cookies["current_user_id"]))
            if request.cookies.get("current_user_id", "").isdigit()
            else None,
        },
    )


def _cents(form, key: str) -> int | None:
    value = str(form.get(key, "")).strip().replace(",", ".")
    if not value:
        return None
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0:
            raise ValueError
        cents = int((amount * 100).quantize(Decimal("1")))
        if cents > 9_223_372_036_854_775_807:
            raise ValueError
        return cents
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Le montant « {key} » est invalide.") from exc


def _optional_int(form, key: str) -> int | None:
    value = str(form.get(key, "")).strip()
    if not value:
        return None
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError(f"La valeur « {key} » doit être un nombre entier.") from exc
    if number < 0 or number > 10000:
        raise ValueError(f"La valeur « {key} » est hors limites.")
    return number


def _form_values(form, listing: Listing) -> dict:
    platform = str(form.get("platform", "leboncoin")).strip()
    config = platform_config(platform)
    title = str(form.get("title", "")).strip()
    description = str(form.get("description", "")).strip()
    name = str(form.get("name", "")).strip()
    public_location = str(form.get("public_location", "")).strip()
    floor = str(form.get("floor", "")).strip() or None
    energy_class = str(form.get("energy_class", "")).strip() or None
    ges_class = str(form.get("ges_class", "")).strip() or None
    notes = str(form.get("notes", "")).strip() or None
    if not name or len(name) > 150:
        raise ValueError("Le nom interne est obligatoire (150 caractères maximum).")
    if len(title) > max(config["title_max_length"], 300):
        raise ValueError("Le titre dépasse la limite autorisée.")
    if len(description) > max(config["description_max_length"], 20_000):
        raise ValueError("La description dépasse la limite autorisée.")
    if len(public_location) > 200 or (floor and len(floor) > 50):
        raise ValueError("La localisation ou l’étage est trop long.")
    if (energy_class and len(energy_class) > 10) or (ges_class and len(ges_class) > 10):
        raise ValueError("La classe énergie ou GES est trop longue.")
    if notes and len(notes) > 10_000:
        raise ValueError("Les notes ne peuvent pas dépasser 10 000 caractères.")
    try:
        surface = str(form.get("surface_m2", "")).strip().replace(",", ".")
        surface_m2 = float(surface) if surface else None
        if surface_m2 is not None and (
            not math.isfinite(surface_m2) or surface_m2 < 0 or surface_m2 > 100_000
        ):
            raise ValueError
        available_text = str(form.get("available_from", "")).strip()
        available_from = date.fromisoformat(available_text) if available_text else None
    except ValueError as exc:
        raise ValueError("La surface ou la date de disponibilité est invalide.") from exc
    attributes = {}
    for key in config["attributes"]:
        value = str(form.get(f"attribute_{key}", "")).strip()
        if value:
            if len(value) > 500:
                raise ValueError(f"Le critère « {key} » est trop long.")
            attributes[key] = value
    if len(attributes) > 30:
        raise ValueError("Trop de critères complémentaires.")
    return {
        "platform": platform,
        "name": name,
        "title": title,
        "description": description,
        "rent_cents": _cents(form, "rent"),
        "charges_cents": _cents(form, "charges"),
        "charges_included": str(form.get("charges_included", "")) == "on",
        "deposit_cents": _cents(form, "deposit"),
        "agency_fees_cents": _cents(form, "agency_fees"),
        "furnished": str(form.get("furnished", "")) == "on",
        "surface_m2": surface_m2,
        "rooms_count": _optional_int(form, "rooms_count"),
        "bedrooms_count": _optional_int(form, "bedrooms_count"),
        "floor": floor,
        "energy_class": energy_class,
        "ges_class": ges_class,
        "available_from": available_from,
        "public_location": public_location,
        "attributes": json.dumps(attributes, ensure_ascii=False),
        "notes": notes,
    }


def _photo_ids(form) -> list[int]:
    try:
        photo_ids = [int(value) for value in form.getlist("photo_ids")]
    except (TypeError, ValueError) as exc:
        raise ValueError("La sélection de photos est invalide.") from exc
    if len(photo_ids) > 200 or any(photo_id <= 0 for photo_id in photo_ids):
        raise ValueError("La sélection de photos est invalide.")
    return photo_ids


@router.post(
    "/properties/{property_id}/listings/new",
)
def listing_new(property_id: int, request: Request, session: Session = Depends(get_session)):
    user, property_ = _member_context(request, session, property_id)
    try:
        listing = create_from_property(session, property_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing.id}/edit", status_code=303
    )


@router.post("/properties/{property_id}/listings/{listing_id}/duplicate")
def listing_duplicate(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user, _property = _member_context(request, session, property_id)
    _listing(session, property_id, listing_id)
    listing = duplicate(session, listing_id, user.id)
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing.id}/edit", status_code=303
    )


@router.get(
    "/properties/{property_id}/listings/{listing_id}/edit",
    response_class=HTMLResponse,
)
def listing_edit_page(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    photos = list(
        session.exec(
            select(Photo)
            .where(Photo.property_id == property_id)
            .order_by(Photo.is_cover.desc(), Photo.room, Photo.taken_at.desc().nullslast(), Photo.id)
        ).all()
    )
    selected_ids = {photo.id for photo in listing_photos(session, listing_id)}
    return _render(
        request,
        "listing_editor.html",
        session,
        property=property_,
        listing=listing,
        photos=photos,
        selected_ids=selected_ids,
        limits=platform_config(listing.platform),
        config=load_config(),
        attributes=json.loads(listing.attributes or "{}"),
        readiness=readiness(session, listing),
        error=None,
        today=date.today().isoformat(),
    )


@router.post("/properties/{property_id}/listings/{listing_id}/edit")
async def listing_save(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    form = await request.form()
    try:
        values = _form_values(form, listing)
        photo_ids = _photo_ids(form)
        set_photos(session, listing, photo_ids)
        update_listing(session, listing, values)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing_id}/edit", status_code=303
    )


@router.post("/properties/{property_id}/listings/{listing_id}/inventory")
def listing_insert_inventory(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    furniture = furniture_text(session, property_id)
    if not furniture:
        raise HTTPException(
            status_code=400,
            detail="Aucun mobilier actif n’est présent dans l’inventaire.",
        )
    listing.description = (
        listing.description.rstrip()
        + ("\n\n" if listing.description.strip() else "")
        + furniture
    )
    update_listing(session, listing, {"description": listing.description})
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing_id}/edit", status_code=303
    )
@router.get(
    "/properties/{property_id}/listings/{listing_id}/publish",
    response_class=HTMLResponse,
)
def listing_publish_page(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    photos = listing_photos(session, listing_id)
    publications = publication_history(session, listing_id)
    return _render(
        request,
        "listing_publish.html",
        session,
        property=property_,
        listing=listing,
        photos=photos,
        publications=publications,
        error=None,
        today=date.today().isoformat(),
        attributes=json.loads(listing.attributes or "{}"),
        attribute_names=platform_config(listing.platform)["attributes"],
    )


@router.post("/properties/{property_id}/listings/{listing_id}/online")
async def listing_mark_online(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    form = await request.form()
    try:
        try:
            published_on = date.fromisoformat(str(form.get("published_on", "")))
        except ValueError:
            raise ValueError("Date de mise en ligne invalide.") from None
        mark_online(session, listing, published_on, str(form.get("external_url", "")).strip() or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing_id}/publish", status_code=303
    )


@router.post("/properties/{property_id}/listings/{listing_id}/close")
async def listing_close(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    form = await request.form()
    try:
        ended_on = date.fromisoformat(str(form.get("ended_on", "")))
        outcome = ListingOutcome(str(form.get("outcome", "")))
        contacts_text = str(form.get("contacts_count", "")).strip()
        contacts_count = int(contacts_text) if contacts_text else None
        notes = str(form.get("notes", "")).strip() or None
        if notes and len(notes) > 10_000:
            raise ValueError("Les notes ne peuvent pas dépasser 10 000 caractères.")
        close_listing(
            session,
            listing,
            ended_on,
            outcome,
            contacts_count,
            notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(
        f"/properties/{property_id}/listings/{listing_id}/publish", status_code=303
    )


@router.get("/properties/{property_id}/listings/{listing_id}/photos.zip")
def listing_photo_zip(
    property_id: int,
    listing_id: int,
    request: Request,
    originals: bool = False,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    try:
        archive_path = create_photo_zip(
            session, listing, settings.data_dir, originals, settings.library_path
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(
        archive_path,
        media_type="application/zip",
        filename=f"annonce-{listing_id}-photos.zip",
        background=BackgroundTask(archive_path.unlink, missing_ok=True),
    )


@router.get("/properties/{property_id}/listings/{listing_id}/photos/{photo_id}")
def listing_photo_download(
    property_id: int,
    listing_id: int,
    photo_id: int,
    request: Request,
    originals: bool = False,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    link = session.exec(
        select(Photo)
        .join(ListingPhoto, ListingPhoto.photo_id == Photo.id)
        .where(
            ListingPhoto.listing_id == listing.id,
            Photo.id == photo_id,
            Photo.property_id == property_id,
        )
    ).first()
    if link is None:
        raise HTTPException(status_code=404, detail="Photo introuvable.")
    extension = ".jpg" if not originals else (mimetypes.guess_extension(link.mime) or ".img")
    if originals:
        try:
            with open_for_read(link, settings.library_path) as source:
                size = source.seek(0, 2)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Fichier introuvable.") from exc
        return StreamingResponse(
            stream_file(link, settings.library_path),
            media_type=link.mime,
            headers={
                "Content-Length": str(size),
                "Content-Disposition": f'attachment; filename="photo-{photo_id}{extension}"',
            },
        )
    path = photo_derivative_path(settings.data_dir, link.sha256, "display")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Fichier photo introuvable.")
    return FileResponse(path, filename=f"photo-{photo_id}{extension}")


@router.get("/properties/{property_id}/listings/{listing_id}/export.txt")
def listing_text_export(
    property_id: int,
    listing_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, _property = _member_context(request, session, property_id)
    listing = _listing(session, property_id, listing_id)
    fields = [
        ("Titre", listing.title),
        ("Description", listing.description),
        ("Loyer", _money_text(listing.rent_cents)),
        ("Charges", _money_text(listing.charges_cents)),
        ("Charges comprises", "Oui" if listing.charges_included else "Non"),
        ("Dépôt de garantie", _money_text(listing.deposit_cents)),
        ("Honoraires", _money_text(listing.agency_fees_cents)),
        ("Meublé", "Oui" if listing.furnished else "Non"),
        ("Surface", f"{number_fr(listing.surface_m2)} m²" if listing.surface_m2 is not None else ""),
        ("Pièces", str(listing.rooms_count or "")),
        ("Chambres", str(listing.bedrooms_count or "")),
        ("Étage", listing.floor or ""),
        ("Classe énergie", listing.energy_class or ""),
        ("GES", listing.ges_class or ""),
        ("Disponible à partir du", listing.available_from.strftime("%d/%m/%Y") if listing.available_from else ""),
        ("Localisation publique", listing.public_location),
    ]
    for key, value in json.loads(listing.attributes or "{}").items():
        fields.append((key.replace("_", " ").capitalize(), value))
    return Response(
        "\n\n".join(f"{label}\n{value}" for label, value in fields if value),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="annonce-{listing_id}.txt"'},
    )


def _money_text(cents: int | None) -> str:
    return "" if cents is None else f"{euros(cents)} €"
