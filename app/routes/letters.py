"""« Courriers »: acceptances, refusals and notices written from ticked options, their drafts,
templates and duplicates, and the lease templates."""

from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import bank_accounts
from app.services import letters as letters_svc
from app.services.activity import log_activity

router = APIRouter()


def _letter(session: Session, user, letter_id: int):
    try:
        letter = letters_svc.get(session, user.id, letter_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if letter.property_id is not None:
        _member_property(session, letter.property_id, user.id)
    return letter


@router.get("/letters", response_class=HTMLResponse)
def letters_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_id = request.query_params.get("property")
    property_ = _member_property(session, int(property_id), user.id) if property_id and property_id.isdigit() else None
    return _render(
        request, "letters.html", session, rows=letters_svc.listing(session, user.id, property_.id if property_ else None),
        filter_property=property_, kinds=letters_svc.KINDS, kind_hints=letters_svc.KIND_HINTS,
        recipients={kind: letters_svc.recipients(session, user.id, kind) for kind in letters_svc.KINDS},
        templates_by_kind={kind: letters_svc.templates_for(session, user.id, kind) for kind in letters_svc.KINDS},
        leases=letters_svc.lease_rows(session, user.id), error=request.query_params.get("error"),
    )


@router.post("/letters")
async def create_letter(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    template = str(form.get("template", "")).strip()
    try:
        letter = letters_svc.create(session, user, str(form.get("kind", "")), str(form.get("recipient", "")),
                                    int(template) if template.isdigit() else None)
    except (ValueError, LookupError) as exc:
        return RedirectResponse(f"/letters?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/letters/{letter.id}", status_code=303)


def _editor(request, session, user, letter, error=None, status_code=200, template="letter_edit.html", saved=False):
    ctx = letters_svc.context(session, user, letter)
    values = letters_svc.values(letter, ctx)
    output = letters_svc.generate(letter, ctx, values)
    response = _render(
        request, template, session, letter=letter, ctx=ctx, values=values, output=output,
        groups=letters_svc.groups(letter.kind, ctx), checks=letters_svc.checks(letter, ctx, values),
        kinds=letters_svc.KINDS, statuses=letters_svc.STATUSES, regime=letters_svc.regime(ctx) if ctx.property_ else "",
        recipients=letters_svc.recipients(session, user.id, letter.kind), recipient=letters_svc.recipient_value(letter),
        placeholders=letters_svc.PLACEHOLDERS, property=ctx.property_, error=error,
        saved_time=datetime.now().strftime("%H:%M") if saved else request.query_params.get("saved"),
        mailed=request.query_params.get("mailed"),
        contact_id=letters_svc.recipient_contact_id(session, letter) if not letter.is_template else None,
        other=letters_svc.OTHER, own_properties=letters_svc.own_properties(session, user.id),
        after_receipt=letters_svc.AFTER_RECEIPT,
        rib_accounts=bank_accounts.accounts(session, user.id),
        rib_default=letters_svc.rib_default(session, user, letter),
    )
    response.status_code = status_code
    return response


@router.get("/letters/{letter_id}", response_class=HTMLResponse)
def letter_page(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    if letter.kind == "lease":  # a lease template is used from the lease page
        return RedirectResponse("/letters#baux", status_code=303)
    return _editor(request, session, user, letter, error=request.query_params.get("error"))


@router.post("/letters/{letter_id}", response_class=HTMLResponse)
async def save_letter(letter_id: int, request: Request, session: Session = Depends(get_session)):
    """Autosave (HTMX: answers the preview) or save and reload the editor."""
    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    if letter.kind == "lease":
        raise HTTPException(status_code=404)
    form = await request.form()
    htmx = request.headers.get("HX-Request") == "true"
    previous = letter.property_id, letter.candidate_id, letter.tenant_id, letters_svc.recipient_value(letter)
    wanted = str(form.get("recipient", letters_svc.recipient_value(letter)))
    if wanted == letters_svc.OTHER and str(form.get("other_property", "")).isdigit():
        target = int(str(form.get("other_property")))
    else:
        target = next((item["property_id"] for item in letters_svc.recipients(session, user.id, letter.kind)
                       if item["value"] == wanted), letter.property_id)
    if target is not None:
        _editable_property(session, target, user.id)
    try:
        letters_svc.save(session, user, letter, form)
    except (ValueError, LookupError) as exc:
        session.rollback()
        if htmx:
            response = _editor(request, session, user, letter, error=str(exc), template="partials/letter_preview.html")
            return response
        return _editor(request, session, user, letter, error=str(exc), status_code=400)
    recipient_changed = (letter.property_id, letter.candidate_id, letter.tenant_id,
                         letters_svc.recipient_value(letter)) != previous
    if htmx and not recipient_changed:
        return _editor(request, session, user, letter, template="partials/letter_preview.html", saved=True)
    if htmx:  # the options depend on the recipient (kind of property, lease): reload the page
        return Response(status_code=204, headers={"HX-Redirect": f"/letters/{letter.id}"})
    return RedirectResponse(f"/letters/{letter.id}?saved={datetime.now():%H:%M}", status_code=303)


@router.post("/letters/{letter_id}/manual")
def manual_text(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letters_svc.start_manual(session, user, _letter(session, user, letter_id))
    return RedirectResponse(f"/letters/{letter_id}#texte", status_code=303)


@router.post("/letters/{letter_id}/generated")
def generated_text(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letters_svc.reset_manual(session, _letter(session, user, letter_id))
    return RedirectResponse(f"/letters/{letter_id}#texte", status_code=303)


@router.post("/letters/{letter_id}/duplicate")
def duplicate_letter(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    copy = letters_svc.duplicate(session, _letter(session, user, letter_id))
    return RedirectResponse(f"/letters/{copy.id}", status_code=303)


@router.post("/letters/{letter_id}/template")
async def letter_as_template(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    template = letters_svc.save_as_template(session, user, letter, str((await request.form()).get("name", "")))
    return RedirectResponse(f"/letters/{template.id}", status_code=303)


@router.post("/letters/{letter_id}/sent")
def letter_sent(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    if letter.is_template:
        raise HTTPException(status_code=400, detail="Un modèle ne s’envoie pas.")
    if letter.property_id is not None:
        _editable_property(session, letter.property_id, user.id)
    letters_svc.mark_sent(session, user, letter)
    if letter.property_id is not None:
        log_activity(session, letter.property_id, user.id, "letter", f"Courrier envoyé : {letter.title}")
    return RedirectResponse(f"/letters/{letter_id}", status_code=303)


@router.post("/letters/{letter_id}/reopen")
def letter_reopen(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letters_svc.reopen(session, _letter(session, user, letter_id))
    return RedirectResponse(f"/letters/{letter_id}", status_code=303)


@router.post("/letters/{letter_id}/delete")
def delete_letter(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    back = f"/letters?property={letter.property_id}" if letter.property_id and not letter.is_template else "/letters"
    letters_svc.delete(session, letter)
    return RedirectResponse(back, status_code=303)


def _pdf(session, user, letter):
    ctx = letters_svc.context(session, user, letter)
    output = letters_svc.generate(letter, ctx)
    if not output.letter or ctx.tenant is None:
        raise HTTPException(status_code=404, detail="Ce courrier n’a pas de lettre à imprimer.")
    return letters_svc.letter_pdf(letter, ctx, output), letters_svc.pdf_filename(letter, ctx), ctx, output


@router.get("/letters/{letter_id}/letter.pdf")
def letter_pdf(letter_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    pdf, filename, _, _ = _pdf(session, user, _letter(session, user, letter_id))
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@router.post("/letters/{letter_id}/mail-draft")
async def letter_mail_draft(letter_id: int, request: Request, session: Session = Depends(get_session)):
    """The e-mail, with the letter attached when there is one, in the drafts of the user's mailbox;
    with the bank details of the account chosen (« rib ») and its RIB document."""
    from app.services import bank_accounts, mailer

    user = _require_user(request, session)
    letter = _letter(session, user, letter_id)
    form = await request.form()
    ctx = letters_svc.context(session, user, letter)
    values = letters_svc.values(letter, ctx)
    output = letters_svc.generate(letter, ctx, values)
    attachments = []
    if output.letter and ctx.tenant is not None:
        attachments.append((letters_svc.pdf_filename(letter, ctx), letters_svc.letter_pdf(letter, ctx, output)))
    account = bank_accounts.get(session, user.id, form.get("rib"))
    body, attachments = bank_accounts.add_to_mail(output.body, attachments, account,
                                                  before=letters_svc.signature_text(letter.kind, ctx, values))
    try:
        url = mailer.save_draft_as_user(session, user, [ctx.email] if ctx.email else [], output.subject, body,
                                        attachments)
    except ValueError as exc:
        return RedirectResponse(f"/letters/{letter_id}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/letters/{letter_id}?mailed={quote(url or 'drafts')}", status_code=303)


# From a contact's « Échanges ».


@router.get("/contacts/{contact_id}/letters", response_class=HTMLResponse)
def contact_letters(contact_id: int, request: Request, session: Session = Depends(get_session)):
    from app.routes.contacts import _member_contact

    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    return _render(request, "partials/contact_letters.html", session, contact=contact,
                   **letters_svc.for_contact(session, user.id, contact_id))


@router.post("/contacts/{contact_id}/letters")
async def contact_letter_new(contact_id: int, request: Request, session: Session = Depends(get_session)):
    from app.routes.contacts import _member_contact

    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    choice = str((await request.form()).get("choice", ""))
    allowed = {item["value"] for item in letters_svc.for_contact(session, user.id, contact_id)["choices"]}
    if choice not in allowed:
        raise HTTPException(status_code=400, detail="Choisissez un message.")
    kind, recipient, _ = choice.split("|")
    target = next((item["property_id"] for item in letters_svc.recipients(session, user.id, kind)
                   if item["value"] == recipient), None)
    if target is not None:
        _editable_property(session, target, user.id)
    letter = letters_svc.create_from_choice(session, user, choice)
    return RedirectResponse(f"/letters/{letter.id}", status_code=303)


# Lease templates, from the lease page.


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/template")
async def lease_template_save(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.routes.landlord import _member_tenant
    from app.services import lease_doc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    if lease_doc.is_standalone(property_):
        raise HTTPException(status_code=404)
    name = str((await request.form()).get("name", ""))
    letters_svc.save_lease_template(session, user, lease_doc.load_options(property_, tenant), name)
    return RedirectResponse(f"/properties/{property_id}/tenants/{tenant_id}/lease?template=saved#modeles", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/template/apply")
async def lease_template_apply(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.routes.landlord import _member_tenant

    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    raw = str((await request.form()).get("template", ""))
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    try:
        letters_svc.apply_lease_template(session, user.id, int(raw) if raw.isdigit() else 0, tenant)
    except (ValueError, LookupError) as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"{back}?template=applied", status_code=303)
