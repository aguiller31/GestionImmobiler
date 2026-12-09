"""« Mes modèles »: each user's lease suggestions and clauses, letter options and phrases, and
list of documents asked of candidates (services/user_templates.py, services/candidate_docs.py)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.models import User
from app.routes.web import _render, _require_user
from app.services import candidate_docs, lease_doc, user_templates
from app.services import letters as letters_svc

router = APIRouter()
BASE = "/settings/templates"


def _sample(user: User) -> letters_svc.Context:
    """A letter without recipient: the options every letter of a kind offers."""
    return letters_svc.Context(landlord=user)


def _letter_sections(user: User) -> list[dict]:
    sections = []
    for kind, title in letters_svc.KINDS.items():
        builtin = letters_svc.builtin_opts(kind, _sample(user))
        changes = user_templates.letter_changes(user, kind)
        effective = {opt.key: opt for opt in user_templates.apply_letter(kind, builtin, user)}
        rows = []
        for opt in builtin:
            if not user_templates.configurable(kind, opt):
                continue
            rows.append({"opt": opt, "default": effective[opt.key].default,
                         "hideable": (kind, opt.key) in user_templates.HIDEABLE,
                         "hidden": set((changes.get("hide") or {}).get(opt.key) or [])})
        sections.append({"kind": kind, "title": title, "rows": rows,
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
        letter_sections=_letter_sections(user),
        docs_tenant_text=tenant_text, docs_guarantor_text=guarantor_text,
        docs_custom=bool(user.candidate_docs_tenant or user.candidate_docs_guarantor),
        docs_forbidden=candidate_docs.forbidden(tenant_text + "\n" + guarantor_text),
        error=error, saved=saved,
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
