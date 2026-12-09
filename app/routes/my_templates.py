"""« Mes modèles »: each user's lease suggestions and clauses, letter options and phrases, and
list of documents asked of candidates (services/user_templates.py, services/candidate_docs.py)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from markupsafe import escape
from sqlmodel import Session, select

from app.db import get_session
from app.models import User
from app.routes.web import _render, _require_user
from app.models import Letter
from app.services import candidate_docs, lease_doc, template_sharing, template_vars, user_templates
from app.services import letters as letters_svc

router = APIRouter()
BASE = "/settings/templates"


def _sample(user: User) -> letters_svc.Context:
    """A letter without recipient: the options every letter of a kind offers."""
    return letters_svc.Context(landlord=user)


STARTER = ("{salutation}\n\n{texte_application}\n\n{phrases}\n\n{signature}")


def _variables(rows: list[tuple[str, str, str]]) -> list[tuple[str, list[tuple[str, str]]]]:
    groups: list[tuple[str, list[tuple[str, str]]]] = []
    for name, label, group in rows:
        if not groups or groups[-1][0] != group:
            groups.append((group, []))
        groups[-1][1].append((name, label))
    return groups


def _letter_sections(session: Session, user: User) -> list[dict]:
    sections = []
    for kind, title in letters_svc.KINDS.items():
        builtin = letters_svc.builtin_opts(kind, _sample(user))
        changes = user_templates.letter_changes(user, kind)
        effective_list = user_templates.apply_letter(kind, builtin, user)
        effective = {opt.key: opt for opt in effective_list}
        labels = changes.get("labels") or {}
        rows = []
        for opt in builtin:
            if not (user_templates.configurable(kind, opt) or opt.type in ("choice", "multi")):
                continue
            renamed = labels.get(opt.key) or {}
            rows.append({"opt": opt, "default": effective[opt.key].default,
                         "configurable": user_templates.configurable(kind, opt),
                         "hideable": user_templates.hideable(kind, opt),
                         "hidden": set((changes.get("hide") or {}).get(opt.key) or []),
                         "renamed": renamed,
                         "extra": user_templates.extra_choices(changes, opt.key) if opt.type == "choice" else [],
                         "free": opt.key in user_templates.FREE_CHOICES})
        own = user_templates.own_text(user, kind)
        sections.append({"kind": kind, "title": title, "rows": rows,
                         "custom": user_templates.custom_options(user, kind),
                         "text": own, "starter": STARTER,
                         "variables": _variables(template_vars.letter_catalogue(effective_list)),
                         "recipients": letters_svc.recipients(session, user.id, kind)[:200],
                         "phrases": user_templates.phrases(user, kind), "changed": bool(changes)})
    return sections


def _page(request: Request, session: Session, user: User, error: str | None = None, saved: str | None = None,
          status_code: int = 200, docs_draft: tuple[str, str] | None = None) -> HTMLResponse:
    prefs = user_templates.load(user)
    lease = prefs.get("lease") or {}
    suggest = lease.get("suggest") or {}
    tenant_text, guarantor_text = docs_draft or candidate_docs.texts(user)
    response = _render(
        request, "my_templates.html", session,
        suggestion_groups=[(title, [(key, label, lease_doc.SUGGESTIONS[key][1], set((suggest.get(key) or {}).get("hide") or []),
                                     (suggest.get(key) or {}).get("add") or []) for key, label in fields])
                           for title, fields in user_templates.SUGGESTION_FIELDS],
        clause_flags=lease_doc.CLAUSE_FLAGS, flag_changes=lease.get("flags") or {},
        my_flags=user_templates.clause_flags(user),
        own_clauses=lease.get("own") or [],
        obsolete=user_templates.obsolete(user),
        guide_letter=template_vars.guide_rows(template_vars.LETTER_VARS),
        guide_message=template_vars.MESSAGE_VARS,
        guide_lease=template_vars.guide_rows(template_vars.LEASE_VARS),
        letter_sections=_letter_sections(session, user),
        custom_types=user_templates.CUSTOM_TYPES, lease_vars=template_vars.lease_catalogue(),
        docs_tenant_text=tenant_text, docs_guarantor_text=guarantor_text,
        docs_custom=bool(user.candidate_docs_tenant or user.candidate_docs_guarantor),
        docs_forbidden=candidate_docs.forbidden(tenant_text + "\n" + guarantor_text),
        share_parts=template_sharing.available_parts(user),
        share_users=[other for other in session.exec(select(User).where(User.id != user.id).order_by(User.name)).all()],
        shares_received=template_sharing.received(session, user), shares_sent=template_sharing.sent(session, user),
        error=error, saved=saved, shared=request.query_params.get("shared"),
    )
    response.status_code = status_code
    return response


@router.get(BASE, response_class=HTMLResponse)
def my_templates(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _page(request, session, user, error=request.query_params.get("error"),
                 saved=request.query_params.get("saved"))


def _save(session: Session, user: User, part: str, value) -> None:
    prefs = user_templates.load(user)
    if part == "lease":
        prefs["lease"] = value
    else:
        letters = dict(prefs.get("letters") or {})
        letters[part] = value
        prefs["letters"] = letters
    user_templates.store(user, prefs)
    session.add(user)
    session.commit()


@router.post(f"{BASE}/lease")
async def save_lease(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        value = {} if form.get("reset") else user_templates.parse_lease(form)
    except ValueError as exc:
        return RedirectResponse(f"{BASE}?error={quote(str(exc))}#bail", status_code=303)
    _save(session, user, "lease", value)
    return RedirectResponse(f"{BASE}?saved=lease#bail", status_code=303)


@router.post(f"{BASE}/letters/{{kind}}")
async def save_letter(kind: str, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    if kind not in letters_svc.KINDS:
        raise HTTPException(status_code=404)
    form = await request.form()
    try:
        value = {} if form.get("reset") else \
            user_templates.parse_letter(kind, letters_svc.builtin_opts(kind, _sample(user)), form)
    except ValueError as exc:
        return RedirectResponse(f"{BASE}?error={quote(str(exc))}#courrier-{kind}", status_code=303)
    _save(session, user, kind, value)
    return RedirectResponse(f"{BASE}?saved={kind}#courrier-{kind}", status_code=303)


@router.post(f"{BASE}/letters/{{kind}}/preview", response_class=HTMLResponse)
async def preview_letter(kind: str, request: Request, session: Session = Depends(get_session)):
    """The message as it would be written with the settings on the form (not saved yet), for a
    recipient chosen among the user's candidates or tenants, or for nobody."""
    user = _require_user(request, session)
    if kind not in letters_svc.KINDS:
        raise HTTPException(status_code=404)
    form = await request.form()
    try:
        changes = user_templates.parse_letter(kind, letters_svc.builtin_opts(kind, _sample(user)), form)
    except ValueError as exc:
        return HTMLResponse(f'<p class="notice error" role="alert">{escape(str(exc))}</p>')
    saved = user.template_prefs
    prefs = user_templates.load(user)
    text = changes.get("text") or {}
    prefs["letters"] = {**(prefs.get("letters") or {}),
                        kind: {**changes, "text": {**text, "on": True}} if text.get("body") else changes}
    with session.no_autoflush:
        try:
            user_templates.store(user, prefs)  # for this preview only: put back below, never committed
            letter = Letter(owner_id=user.id, kind=kind, title="Aperçu")
            try:
                letters_svc.set_recipient(session, letter, user.id, str(form.get("preview_for", "")))
            except ValueError:
                pass
            ctx = letters_svc.context(session, user, letter)
            output = letters_svc.generate(letter, ctx)
        finally:
            user.template_prefs = saved
    session.rollback()
    return HTMLResponse(f'<p class="tpl-preview-subject"><strong>Objet :</strong> {escape(output.subject)}</p>'
                        f'<pre class="tpl-preview-body">{escape(output.body)}</pre>')


@router.post(f"{BASE}/documents", response_class=HTMLResponse)
async def save_documents(request: Request, session: Session = Depends(get_session)):
    """The documents asked of candidates: the user's, shared by all their properties."""
    user = _require_user(request, session)
    form = await request.form()
    tenant_text, guarantor_text = str(form.get("tenant", "")), str(form.get("guarantor", ""))
    try:
        if form.get("reset"):
            user.candidate_docs_tenant = user.candidate_docs_guarantor = None
        else:
            candidate_docs.save(user, tenant_text, guarantor_text)
    except ValueError as exc:
        session.refresh(user)
        return _page(request, session, user, error=str(exc), status_code=400, docs_draft=(tenant_text, guarantor_text))
    session.add(user)
    session.commit()
    return RedirectResponse(f"{BASE}?saved=documents#pieces", status_code=303)


@router.post(f"{BASE}/share")
async def share_templates(request: Request, session: Session = Depends(get_session)):
    """Sends a copy of parts of the user's templates to another user or to all of them."""
    user = _require_user(request, session)
    form = await request.form()
    try:
        count = template_sharing.send(session, user, str(form.get("to", "")), [str(v) for v in form.getlist("part")],
                                      str(form.get("message", "")))
    except ValueError as exc:
        return RedirectResponse(f"{BASE}?error={quote(str(exc))}#partage", status_code=303)
    return RedirectResponse(f"{BASE}?shared=sent{count}#partage", status_code=303)


@router.post(f"{BASE}/share/{{share_id}}/{{action}}")
async def answer_share(share_id: int, action: str, request: Request, session: Session = Depends(get_session)):
    """« merge » / « replace »: the share is taken into the user's templates; « ignore »: dropped;
    « withdraw »: the sender takes it back."""
    user = _require_user(request, session)
    form = await request.form()
    try:
        if action in ("merge", "replace"):
            template_sharing.accept(session, user, share_id, action, [str(v) for v in form.getlist("part")])
        elif action == "ignore":
            template_sharing.ignore(session, user, share_id)
        elif action == "withdraw":
            template_sharing.withdraw(session, user, share_id)
        else:
            raise HTTPException(status_code=404)
    except LookupError as exc:
        raise HTTPException(status_code=404) from exc
    except ValueError as exc:
        return RedirectResponse(f"{BASE}?error={quote(str(exc))}#partage", status_code=303)
    return RedirectResponse(f"{BASE}?shared={action}#partage", status_code=303)
