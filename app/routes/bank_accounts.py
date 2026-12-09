"""« Mes comptes bancaires » in « Mes réglages »: the user's IBANs and the RIB documents of their
bank, offered in the e-mails asking for a payment (services/bank_accounts.py)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _require_user
from app.services import bank_accounts

router = APIRouter()
BACK = "/settings/account"


async def _upload(form) -> tuple[str, bytes] | None:
    upload = form.get("doc")
    if not hasattr(upload, "read"):
        return None
    raw = await upload.read(bank_accounts.MAX_DOC + 1)
    return (upload.filename or "", raw) if raw else None


def _mine(session: Session, user_id: int, account_id: int):
    account = bank_accounts.get(session, user_id, account_id)
    if account is None:
        raise HTTPException(status_code=404)
    return account


@router.post("/settings/bank-accounts")
async def add_account(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        bank_accounts.save(session, user, form, await _upload(form))
    except ValueError as exc:
        return RedirectResponse(f"{BACK}?bank_error={quote(str(exc))}#comptes", status_code=303)
    return RedirectResponse(f"{BACK}?bank=saved#comptes", status_code=303)


@router.post("/settings/bank-accounts/{account_id}")
async def edit_account(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    account = _mine(session, user.id, account_id)
    form = await request.form()
    try:
        bank_accounts.save(session, user, form, await _upload(form), account)
    except ValueError as exc:
        session.rollback()
        return RedirectResponse(f"{BACK}?bank_error={quote(str(exc))}#comptes", status_code=303)
    return RedirectResponse(f"{BACK}?bank=saved#comptes", status_code=303)


@router.post("/settings/bank-accounts/{account_id}/delete")
def delete_account(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    bank_accounts.delete(session, _mine(session, user.id, account_id))
    return RedirectResponse(f"{BACK}?bank=deleted#comptes", status_code=303)


@router.post("/settings/bank-accounts/{account_id}/doc/delete")
def delete_doc(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    bank_accounts.remove_doc(session, _mine(session, user.id, account_id))
    return RedirectResponse(f"{BACK}?bank=saved#comptes", status_code=303)


@router.get("/settings/bank-accounts/{account_id}/rib")
def rib_document(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    account = _mine(session, user.id, account_id)
    if not account.doc:
        raise HTTPException(status_code=404)
    return Response(account.doc, media_type=account.doc_mime or "application/octet-stream",
                    headers={"Content-Disposition": f'inline; filename="{account.doc_name or "RIB"}"',
                             "Cache-Control": "private, no-store"})
