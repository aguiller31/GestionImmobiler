from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func
from sqlmodel import Session, select
from starlette.templating import Jinja2Templates

from app.db import get_session
from app.models import (
    DocumentCategory,
    ApplicationDocument,
    Contact,
    ContactAlias,
    ContactKind,
    ContactProperty,
    ContactRole,
    Document,
    DocumentContact,
    DocumentContactSource,
    DocumentContactStatus,
    Folder,
    LoanApplication,
    Property,
    PropertyMember,
    User,
)
from app.services.contacts import (
    add_email,
    deletion_blockers,
    add_phone,
    apply_primary_points,
    list_contact_points,
    remove_email,
    remove_phone,
    add_alias,
    contact_is_visible,
    create_contact,
    find_candidates,
    link_application_documents,
    link_document,
    link_documents,
    link_leases,
    link_property,
    list_contacts_for_property,
    list_property_contacts,
    list_visible_contacts,
    merge_contacts,
    rename_on_leases,
    suggest_document_links,
)
from app.services import contact_roles as roles_svc
from app.services.text import normalize
from app.services.contact_points import normalize_phone
from urllib.parse import quote

from app.services.documents import FILE_TYPES as DOCUMENT_FILE_TYPES
from app.services.interactions import ago_label, last_contact_info
from app.services.text_index import text_index_available
from app.services.users import list_users
from app.services.formatting import register_filters


APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
router = APIRouter()

ROLE_LABELS = roles_svc.ROLE_LABELS
SOURCE_LABELS = {
    DocumentContactSource.MANUAL: "Manuel",
    DocumentContactSource.AI_IMPORT: "IA",
    DocumentContactSource.TEXT_MATCH: "Suggéré",
}


def _current_user(request: Request, session: Session) -> User | None:
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        return None
    return session.get(User, int(raw_id))


def _require_user(request: Request, session: Session) -> User:
    user = _current_user(request, session)
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _member_property(session: Session, property_id: int, user_id: int) -> Property:
    property_ = session.exec(
        select(Property)
        .join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(Property.id == property_id, PropertyMember.user_id == user_id)
    ).first()
    if property_ is None:
        raise HTTPException(status_code=404, detail="Bien introuvable")
    return property_


def _member_contact(session: Session, contact_id: int, user_id: int) -> Contact:
    contact = session.get(Contact, contact_id)
    if contact is None or not contact_is_visible(session, contact_id, user_id):
        raise HTTPException(status_code=404, detail="Contact introuvable")
    return contact


def _parse_role(value: str | None) -> ContactRole | None:
    if not value:
        return None
    try:
        return ContactRole(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Rôle invalide.") from exc


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date invalide.") from exc


def property_contacts(session: Session, property_id: int, user_id: int):
    return list_property_contacts(session, property_id, user_id)


@router.get("/contacts", response_class=HTMLResponse)
def contacts_page(
    request: Request,
    query: str = "",
    role: str = "",
    property_id: int | None = None,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    from app.services.candidate_contacts import purge_orphans  # noqa: PLC0415

    purge_orphans(session, user.id)
    if len(query) > 200:
        raise HTTPException(status_code=400, detail="La recherche est trop longue.")
    if property_id is not None:
        _member_property(session, property_id, user.id)
    try:
        selected_role = ContactRole(role) if role else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Rôle invalide.") from exc

    contacts = list_visible_contacts(session, user.id)
    contact_ids = [item.id for item in contacts]
    aliases = session.exec(
        select(ContactAlias).where(ContactAlias.contact_id.in_(contact_ids))
    ).all() if contact_ids else []
    aliases_by_contact: dict[int, list[str]] = {}
    for alias in aliases:
        aliases_by_contact.setdefault(alias.contact_id, []).append(alias.alias)

    associations_query = select(ContactProperty).where(
        ContactProperty.contact_id.in_(contact_ids)
    ) if contact_ids else None
    associations = session.exec(associations_query).all() if associations_query is not None else []
    visible_property_ids = set(
        session.exec(
            select(PropertyMember.property_id).where(PropertyMember.user_id == user.id)
        ).all()
    )
    roles_by_contact: dict[int, list[ContactProperty]] = {}
    for association in associations:
        if association.property_id in visible_property_ids:
            roles_by_contact.setdefault(association.contact_id, []).append(association)

    matching = []
    search_norm = normalize(query)
    for contact in contacts:
        contact_roles = roles_by_contact.get(contact.id, [])
        if selected_role and not any(item.role == selected_role for item in contact_roles):
            continue
        if property_id and not any(
            item.property_id == property_id for item in contact_roles
        ):
            continue
        if search_norm and not any(
            search_norm in normalize(value or "")
            for value in [
                contact.display_name,
                contact.email,
                contact.phone,
                *aliases_by_contact.get(contact.id, []),
            ]
        ):
            continue
        matching.append(contact)

    counts = dict(
        session.exec(
            select(DocumentContact.contact_id, func.count(DocumentContact.id))
            .join(Document, Document.id == DocumentContact.document_id)
            .join(PropertyMember, PropertyMember.property_id == Document.property_id)
            .where(
                DocumentContact.contact_id.in_([item.id for item in matching]),
                DocumentContact.status != DocumentContactStatus.REJECTED,
                PropertyMember.user_id == user.id,
                Document.trashed_at.is_(None),
            )
            .group_by(DocumentContact.contact_id)
        ).all()
    ) if matching else {}
    property_rows = list(
        session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(PropertyMember.user_id == user.id)
            .order_by(Property.name)
        ).all()
    )
    last_contacts = {
        contact_id: ago_label(moment)
        for contact_id, moment in last_contact_info(
            session, [item.id for item in matching], user.id
        ).items()
    }
    return templates.TemplateResponse(
        request=request,
        name="contacts.html",
        context={
            "last_contacts": last_contacts,
            "users": list_users(session),
            "current_user": user,
            "contacts": matching,
            "aliases_by_contact": aliases_by_contact,
            "roles_by_contact": roles_by_contact,
            "document_counts": counts,
            "properties": property_rows,
            "roles": list(ContactRole),
            "role_labels": ROLE_LABELS,
            "selected_role": selected_role,
            "property_id": property_id,
            "query": query,
        },
    )


@router.post("/contacts")
async def quick_add_contact(
    request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    form = await request.form()
    property_value = str(form.get("property_id", "")).strip()
    property_id = None
    property_role = None
    if property_value:
        try:
            property_id = int(property_value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Bien invalide.") from exc
        _member_property(session, property_id, user.id)
        property_role = _parse_role(str(form.get("role", "")) or ContactRole.OTHER.value)
    try:
        contact = create_contact(
            session,
            str(form.get("kind", ContactKind.PERSON.value)),
            str(form.get("display_name", "")),
            user.id,
            first_name=str(form.get("first_name", "")),
            last_name=str(form.get("last_name", "")),
            organization_name=str(form.get("organization_name", "")),
            email=str(form.get("email", "")),
            phone=str(form.get("phone", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if property_id is not None:
        link_property(
            session,
            contact.id,
            property_id,
            property_role,
        )
    if request.headers.get("HX-Request"):
        return Response(
            status_code=204,
            headers={"HX-Redirect": f"/contacts/{contact.id}"},
        )
    return RedirectResponse(f"/contacts/{contact.id}", status_code=303)


@router.get("/contacts/{contact_id}", response_class=HTMLResponse)
def contact_page(
    contact_id: int,
    request: Request,
    scan_duration_ms: float | None = None,
    suggested: int | None = None,
    linked: int | None = None,
    error: str = "",
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    aliases = list(
        session.exec(
            select(ContactAlias)
            .where(ContactAlias.contact_id == contact_id)
            .order_by(ContactAlias.alias.collate("NOCASE"))
        ).all()
    )
    property_roles = list(
        session.exec(
            select(ContactProperty, Property)
            .join(Property, Property.id == ContactProperty.property_id)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(
                ContactProperty.contact_id == contact_id,
                PropertyMember.user_id == user.id,
            )
            .order_by(Property.name, ContactProperty.role)
        ).all()
    )
    property_roles = roles_svc.current_first(property_roles)
    document_rows = list(
        session.exec(
            select(DocumentContact, Document, Property, Folder)
            .join(Document, Document.id == DocumentContact.document_id)
            .join(Property, Property.id == Document.property_id)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .outerjoin(Folder, Folder.id == Document.folder_id)
            .where(
                DocumentContact.contact_id == contact_id,
                DocumentContact.status != DocumentContactStatus.REJECTED,
                PropertyMember.user_id == user.id,
                Document.trashed_at.is_(None),
            )
            .order_by(
                Property.name,
                Folder.name.collate("NOCASE"),
                Document.doc_date.desc().nullslast(),
                Document.id.desc(),
            )
        ).all()
    )
    document_ids = list({document.id for _, document, _, _ in document_rows})
    property_ids = list({property_.id for _, _, property_, _ in document_rows})
    folders_by_id = {
        folder.id: folder
        for folder in session.exec(
            select(Folder).where(Folder.property_id.in_(property_ids))
        ).all()
    } if property_ids else {}
    folder_paths: dict[int, str] = {}
    for folder_id, folder in folders_by_id.items():
        names = [folder.name]
        parent_id = folder.parent_id
        while parent_id is not None and parent_id in folders_by_id:
            parent = folders_by_id[parent_id]
            names.append(parent.name)
            parent_id = parent.parent_id
        folder_paths[folder_id] = " / ".join(reversed(names))
    application_rows = session.exec(
        select(ApplicationDocument.document_id, LoanApplication.id, LoanApplication.bank_name)
        .join(LoanApplication, LoanApplication.id == ApplicationDocument.application_id)
        .where(ApplicationDocument.document_id.in_(document_ids))
    ).all() if document_ids else []
    applications_by_document: dict[int, list[tuple[int, str]]] = {}
    for document_id, application_id, bank_name in application_rows:
        applications_by_document.setdefault(document_id, []).append(
            (application_id, bank_name)
        )
    grouped_documents: dict[int, dict] = {}
    for link, document, property_, folder in document_rows:
        group = grouped_documents.setdefault(
            property_.id, {"property": property_, "folders": {}}
        )
        folder_label = folder_paths.get(folder.id, "Non classés") if folder else "Non classés"
        folder_group = group["folders"].setdefault(
            folder_label, {"label": folder_label, "documents": []}
        )
        folder_group["documents"].append(
            {
                "link": link,
                "document": document,
                "property": property_,
                "applications": applications_by_document.get(document.id, []),
            }
        )
    document_groups = [
        {
            "property": group["property"],
            "folders": list(group["folders"].values()),
        }
        for group in grouped_documents.values()
    ]
    visible_contacts = list_visible_contacts(session, user.id)
    folders = list(
        session.exec(
            select(Folder)
            .join(PropertyMember, PropertyMember.property_id == Folder.property_id)
            .where(PropertyMember.user_id == user.id)
            .order_by(Folder.property_id, Folder.name)
        ).all()
    )
    properties = list(
        session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(PropertyMember.user_id == user.id)
            .order_by(Property.name)
        ).all()
    )
    applications = list(
        session.exec(
            select(LoanApplication)
            .join(PropertyMember, PropertyMember.property_id == LoanApplication.property_id)
            .where(PropertyMember.user_id == user.id)
            .order_by(LoanApplication.bank_name)
        ).all()
    )
    return templates.TemplateResponse(
        request=request,
        name="contact_detail.html",
        context={
            "users": list_users(session),
            "current_user": user,
            "contact": contact,
            "aliases": aliases,
            "property_roles": property_roles,
            "document_rows": document_rows,
            "document_groups": document_groups,
            "applications_by_document": applications_by_document,
            "visible_contacts": visible_contacts,
            "folders": folders,
            "properties": properties,
            "applications": applications,
            "roles": list(ContactRole),
            "role_labels": ROLE_LABELS,
            "source_labels": SOURCE_LABELS,
            "text_search_enabled": text_index_available(),
            "scan_duration_ms": scan_duration_ms,
            "suggested": suggested,
            "linked": linked,
            "error": error[:300],
            "delete_error": request.query_params.get("delete_error", "")[:500],
            "link_error": request.query_params.get("link_error", "")[:300],
            "categories": list(DocumentCategory),
            "file_types": DOCUMENT_FILE_TYPES,
            "deletion_blockers": deletion_blockers(session, contact),
            "nextcloud_ready": _nextcloud_account(session, user.id) is not None,
            "nextcloud_message": request.query_params.get("nextcloud", "")[:300],
        },
    )


def _nextcloud_account(session: Session, user_id: int):
    """The user's own Nextcloud account, when complete (contacts are sent only there)."""
    from app.services import calendar_sync  # noqa: PLC0415

    account = calendar_sync.get_account(session, user_id)
    return account if account is not None and account.app_password else None


@router.post("/contacts/{contact_id}/nextcloud")
def send_contact_to_nextcloud(contact_id: int, request: Request, session: Session = Depends(get_session)):
    """Copy the contact to the user's Nextcloud address book (created or updated)."""
    from app.config import settings  # noqa: PLC0415
    from app.services import carddav  # noqa: PLC0415

    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    account = _nextcloud_account(session, user.id)
    if account is None:
        raise HTTPException(status_code=400, detail="Aucun compte Nextcloud n’est configuré : renseignez-le "
                                                    "dans Mes réglages pour envoyer vos contacts.")
    try:
        message = carddav.send_contact(session, account, contact, timeout=settings.caldav_timeout_sec)
    except carddav.CalDavError as exc:
        return RedirectResponse(f"/contacts/{contact_id}?error={quote(f'Envoi vers Nextcloud impossible : {exc}')}",
                                status_code=303)
    return RedirectResponse(f"/contacts/{contact_id}?nextcloud={quote(message)}", status_code=303)


@router.post("/contacts/{contact_id}/edit")
async def edit_contact(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    form = await request.form()
    display_name = str(form.get("display_name", "")).strip()
    email = str(form.get("email", "")).strip() or None
    phone = str(form.get("phone", "")).strip() or None
    address = str(form.get("address", "")).strip() or None
    notes = str(form.get("notes", "")).strip() or None
    if not display_name or len(display_name) > 200:
        raise HTTPException(status_code=400, detail="Le nom est obligatoire.")
    if email and (len(email) > 254 or "@" not in email):
        raise HTTPException(status_code=400, detail="L’adresse e-mail est invalide.")
    if phone and (len(phone) > 50 or not normalize_phone(phone)):
        return RedirectResponse(
            f"/contacts/{contact_id}?error={quote('Le numéro de téléphone est invalide.')}",
            status_code=303,
        )
    if address and len(address) > 500:
        raise HTTPException(status_code=400, detail="L’adresse est trop longue.")
    if notes and len(notes) > 10000:
        raise HTTPException(status_code=400, detail="Les notes sont trop longues.")
    fields = {
        "first_name": str(form.get("first_name", "")).strip(),
        "last_name": str(form.get("last_name", "")).strip(),
        "organization_name": str(form.get("organization_name", "")).strip(),
    }
    if len(fields["first_name"]) > 100 or len(fields["last_name"]) > 100:
        raise HTTPException(status_code=400, detail="Le prénom ou le nom est trop long.")
    if len(fields["organization_name"]) > 200:
        raise HTTPException(status_code=400, detail="Le nom de l’organisation est trop long.")
    try:
        contact.kind = ContactKind(str(form.get("kind", contact.kind.value)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Type de contact invalide.") from exc
    # Leases typed without picking this contact are linked first (matched on the old details),
    # so the edit reaches them too.
    link_leases(session, contact)
    old_email, old_phone, old_name = contact.email, contact.phone, contact.display_name
    contact.display_name = display_name
    contact.first_name = fields["first_name"] or None
    contact.last_name = fields["last_name"] or None
    contact.organization_name = fields["organization_name"] or None
    contact.email = email
    contact.phone = phone
    contact.address = address
    contact.notes = notes
    session.add(contact)
    apply_primary_points(session, contact, old_email, old_phone)
    rename_on_leases(session, contact, old_name)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/aliases")
async def create_alias(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    try:
        add_alias(session, contact_id, str(form.get("alias", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/aliases/{alias_id}/delete")
def delete_alias(
    contact_id: int, alias_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    alias = session.get(ContactAlias, alias_id)
    if alias is None or alias.contact_id != contact_id:
        raise HTTPException(status_code=404, detail="Alias introuvable")
    session.delete(alias)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/properties")
async def add_property_role(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    try:
        property_id = int(str(form.get("property_id", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Bien invalide.") from exc
    _member_property(session, property_id, user.id)
    start_date = _parse_date(str(form.get("start_date", "")) or None)
    end_date = _parse_date(str(form.get("end_date", "")) or None)
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=400, detail="La fin précède le début.")
    role = _parse_role(str(form.get("role", "")))
    if role is None:
        raise HTTPException(status_code=400, detail="Le rôle est obligatoire.")
    try:
        link_property(
            session,
            contact_id,
            property_id,
            role,
            start_date=start_date,
            end_date=end_date,
            notes=str(form.get("notes", "")),
            former=bool(form.get("former")),
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if link_leases(session, session.get(Contact, contact_id)):
        session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/properties/{association_id}/former")
async def toggle_former_role(
    contact_id: int,
    association_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    """Mark a role as former (« ancien syndic ») or current again."""
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    association = session.get(ContactProperty, association_id)
    if association is None or association.contact_id != contact_id:
        raise HTTPException(status_code=404, detail="Rôle introuvable")
    _member_property(session, association.property_id, user.id)
    if association.role not in roles_svc.TOGGLABLE:
        raise HTTPException(status_code=400, detail="Le rôle de locataire suit les baux.")
    association.former = (await request.form()).get("former") == "1"
    if not association.former and association.end_date and association.end_date < date.today():
        association.end_date = None  # current again: a past end date would keep it former
    session.add(association)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/keep")
def keep_contact(contact_id: int, request: Request, session: Session = Depends(get_session)):
    """A candidate's temporary contact becomes an ordinary one (kept after the candidate)."""
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    contact.temporary = False
    session.add(contact)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/delete")
def delete_contact_route(contact_id: int, request: Request, session: Session = Depends(get_session)):
    """Delete a contact; refused while they are the tenant of a lease in progress."""
    from app.services.contacts import delete_contact

    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    try:
        name = delete_contact(session, contact)
    except ValueError as exc:
        return RedirectResponse(f"/contacts/{contact_id}?delete_error={quote(str(exc))}#supprimer", status_code=303)
    return RedirectResponse(f"/contacts?deleted={quote(name)}", status_code=303)


@router.post("/contacts/{contact_id}/properties/{association_id}/delete")
def delete_property_role(
    contact_id: int,
    association_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    association = session.get(ContactProperty, association_id)
    if association is None or association.contact_id != contact_id:
        raise HTTPException(status_code=404, detail="Rôle introuvable")
    _member_property(session, association.property_id, user.id)
    session.delete(association)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/properties/{property_id}/documents/{document_id}/contacts")
async def add_document_contact(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = session.get(Document, document_id)
    if document is None or document.property_id != property_id:
        raise HTTPException(status_code=404, detail="Document introuvable")
    form = await request.form()
    contact_id_text = str(form.get("contact_id", "")).strip()
    role = _parse_role(str(form.get("role", "")) or None)
    if contact_id_text:
        try:
            contact_id = int(contact_id_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Contact invalide.") from exc
        _member_contact(session, contact_id, user.id)
    else:
        kind = str(form.get("kind", ContactKind.PERSON.value))
        try:
            contact = create_contact(
                session,
                kind,
                str(form.get("display_name", "")),
                user.id,
                first_name=str(form.get("first_name", "")),
                last_name=str(form.get("last_name", "")),
                organization_name=str(form.get("organization_name", "")),
                email=str(form.get("email", "")),
                phone=str(form.get("phone", "")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        contact_id = contact.id
    try:
        link_document(
            session,
            document_id,
            contact_id,
            role=role,
            source=DocumentContactSource.MANUAL,
            status=DocumentContactStatus.CONFIRMED,
        )
        link_property(
            session,
            contact_id,
            property_id,
            role or ContactRole.OTHER,
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(
        f"/properties/{property_id}/documents/{document_id}/preview",
        status_code=303,
    )


@router.post("/properties/{property_id}/documents/{document_id}/contacts/{link_id}/status")
async def update_document_contact_status(
    property_id: int,
    document_id: int,
    link_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = session.get(Document, document_id)
    link = session.get(DocumentContact, link_id)
    if document is None or document.property_id != property_id or link is None or link.document_id != document_id:
        raise HTTPException(status_code=404, detail="Lien introuvable")
    _member_contact(session, link.contact_id, user.id)
    form = await request.form()
    try:
        link.status = DocumentContactStatus(str(form.get("status", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Statut invalide.") from exc
    session.add(link)
    session.commit()
    return RedirectResponse(
        f"/properties/{property_id}/documents/{document_id}/preview",
        status_code=303,
    )


@router.post("/properties/{property_id}/documents/{document_id}/contacts/{link_id}/delete")
def delete_document_contact(
    property_id: int,
    document_id: int,
    link_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    link = session.get(DocumentContact, link_id)
    if link is None or link.document_id != document_id:
        raise HTTPException(status_code=404, detail="Lien introuvable")
    document = session.get(Document, document_id)
    if document is None or document.property_id != property_id:
        raise HTTPException(status_code=404, detail="Document introuvable")
    session.delete(link)
    session.commit()
    return RedirectResponse(
        f"/properties/{property_id}/documents/{document_id}/preview",
        status_code=303,
    )


@router.post("/contacts/{contact_id}/documents/{link_id}/delete")
def unlink_contact_document(
    contact_id: int,
    link_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    link = session.get(DocumentContact, link_id)
    if link is None or link.contact_id != contact_id:
        raise HTTPException(status_code=404, detail="Lien introuvable")
    document = session.get(Document, link.document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document introuvable")
    _member_property(session, document.property_id, user.id)
    session.delete(link)
    session.commit()
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/documents")
async def link_one_document(contact_id: int, request: Request, session: Session = Depends(get_session)):
    """« Lier un document » from the contact's page: any document of the user's properties."""
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    try:
        document_id = int(str(form.get("document_id", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Choisissez un document.") from exc
    document = session.get(Document, document_id)
    if document is None or document.trashed_at is not None:
        raise HTTPException(status_code=404, detail="Document introuvable")
    _member_property(session, document.property_id, user.id)
    role = _parse_role(str(form.get("role", "")) or None)
    try:
        link_document(session, document_id, contact_id, role=role, source=DocumentContactSource.MANUAL,
                      status=DocumentContactStatus.CONFIRMED)
        link_property(session, contact_id, document.property_id, role or ContactRole.OTHER)
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}?linked=1#appears-in", status_code=303)


# The fields of « Lier en une fois les documents d'une recherche »: those of the page of all
# documents (services/documents.list_user_documents), the folder and the column filters.
SEARCH_FIELDS = ("property_id", "folder", "search", "category", "tag", "name", "file_type", "date_from", "date_to")


@router.post("/contacts/{contact_id}/link-search")
async def bulk_link_search(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    """Link at once every document a search of the documents finds (the same search as the page
    of all documents), and the contact to each property they belong to."""
    from app.services.documents import ColumnFilters, folder_with_subfolders, matching_user_document_ids

    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    values = {key: str(form.get(key, "") or "").strip()[:100] for key in SEARCH_FIELDS}
    if not any(values.values()):
        return RedirectResponse(f"/contacts/{contact_id}?link_error={quote('Choisissez au moins un critère de recherche.')}#lier",
                                status_code=303)
    property_ids = [item.id for item in session.exec(
        select(Property).join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(PropertyMember.user_id == user.id)).all()]
    try:
        folder_ids = None
        if values["folder"]:
            if not values["folder"].isdigit():
                raise ValueError("Dossier invalide.")
            _folder_property, folder_ids = folder_with_subfolders(session, int(values["folder"]), property_ids)
        if values["property_id"] and not values["property_id"].isdigit():
            raise ValueError("Bien invalide.")
        document_ids = matching_user_document_ids(
            session, property_ids,
            property_id=int(values["property_id"]) if values["property_id"] else None,
            category=values["category"], search=values["search"], tag=values["tag"],
            column_filters=ColumnFilters.from_query(values), folder_ids=folder_ids)
        role = _parse_role(str(form.get("role", "")) or None)
        count = link_documents(session, contact_id, document_ids, role=role)
        touched = session.exec(select(Document.property_id).where(Document.id.in_(document_ids)).distinct()).all() \
            if document_ids else []
        for property_id in touched:
            link_property(session, contact_id, property_id, role or ContactRole.OTHER)
    except (ValueError, LookupError) as exc:
        return RedirectResponse(f"/contacts/{contact_id}?link_error={quote(str(exc))}#lier", status_code=303)
    return RedirectResponse(f"/contacts/{contact_id}?linked={count}", status_code=303)


@router.post("/contacts/{contact_id}/link-application")
async def bulk_link_application(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    try:
        application_id = int(str(form.get("application_id", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Demande invalide.") from exc
    application = session.get(LoanApplication, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Demande introuvable")
    _member_property(session, application.property_id, user.id)
    try:
        role = _parse_role(str(form.get("role", "")) or None)
        count = link_application_documents(
            session,
            contact_id,
            application_id,
            role=role,
        )
        if count:
            link_property(
                session,
                contact_id,
                application.property_id,
                role or ContactRole.OTHER,
            )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}?linked={count}", status_code=303)


@router.post("/contacts/{contact_id}/search-documents")
def search_contact_documents(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    if not text_index_available():
        raise HTTPException(status_code=404, detail="L’index textuel est désactivé.")
    try:
        result = suggest_document_links(session, contact_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(
        f"/contacts/{contact_id}?scan_duration_ms={result['duration_ms']}"
        f"&suggested={result['created']}",
        status_code=303,
    )


@router.post("/contacts/{drop_id}/merge/confirm", response_class=HTMLResponse)
async def confirm_merge(
    drop_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    drop = _member_contact(session, drop_id, user.id)
    form = await request.form()
    try:
        keep_id = int(str(form.get("keep_id", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Contact à conserver invalide.") from exc
    keep = _member_contact(session, keep_id, user.id)
    return templates.TemplateResponse(
        request=request,
        name="contact_merge_confirm.html",
        context={
            "users": list_users(session),
            "current_user": user,
            "drop": drop,
            "keep": keep,
        },
    )


@router.post("/contacts/{drop_id}/merge")
async def merge_contact_route(
    drop_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, drop_id, user.id)
    form = await request.form()
    if form.get("confirmed") != "on":
        raise HTTPException(status_code=400, detail="Confirmez la fusion.")
    try:
        keep_id = int(str(form.get("keep_id", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Contact à conserver invalide.") from exc
    _member_contact(session, keep_id, user.id)
    try:
        merge_contacts(session, keep_id, drop_id)
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{keep_id}", status_code=303)


@router.get("/contacts/{contact_id}/candidates")
def contact_candidates(
    contact_id: int,
    request: Request,
    name: str = "",
    email: str = "",
    phone: str = "",
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    candidates = find_candidates(
        session, name, email, phone, user_id=user.id
    )
    return [
        {"id": contact.id, "display_name": contact.display_name}
        for contact in candidates
    ]
