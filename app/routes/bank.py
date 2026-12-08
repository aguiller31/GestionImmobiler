"""« Relevé bancaire » page: import a statement, confirm the suggested rent payments."""

import json
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import BankTransaction, Tenant
from app.routes.web import _render, _require_user
from app.services import bank
from app.services import rent as rent_svc

router = APIRouter()
MAX_FILE = 5 * 1024 * 1024


def _page(request, session, user, credits=None, error=None, message=None, status_code=200):
    tenants = bank.tenants_for(session, user.id)
    recent = session.exec(
        select(BankTransaction, Tenant.name).join(Tenant, Tenant.id == BankTransaction.tenant_id, isouter=True)
        .where(BankTransaction.user_id == user.id).order_by(BankTransaction.recorded_at.desc()).limit(20)
    ).all()
    response = _render(
        request, "bank.html", session, credits=credits, tenants=tenants, recent=recent,
        error=error, message=message, month_label=lambda key: rent_svc.month_label(rent_svc.parse_month(key)),
    )
    response.status_code = status_code
    return response


@router.get("/finances/bank", response_class=HTMLResponse)
def bank_page(request: Request, session: Session = Depends(get_session)):
    return _page(request, session, _require_user(request, session))


@router.post("/finances/bank/preview", response_class=HTMLResponse)
async def bank_preview(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    upload = form.get("statement")
    if upload is None or not getattr(upload, "filename", ""):
        return _page(request, session, user, error="Choisissez le fichier du relevé.", status_code=400)
    data = await upload.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        return _page(request, session, user, error="Fichier trop gros (5 Mo maximum).", status_code=400)
    try:
        credits = bank.suggest(session, user.id, bank.parse(upload.filename, data))
    except ValueError as exc:
        return _page(request, session, user, error=str(exc), status_code=400)
    if not credits:
        return _page(request, session, user, error="Aucun crédit (virement reçu) dans ce relevé.", status_code=400)
    return _page(request, session, user, credits=credits)


@router.post("/finances/bank/record", response_class=HTMLResponse)
async def bank_record(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    items = []
    for key in form.keys():
        if not key.startswith("use_"):
            continue
        index = key[4:]
        try:
            line = json.loads(str(form.get(f"line_{index}", "")))
            tenant_id = int(str(form.get(f"tenant_{index}", "")))
            month = str(form.get(f"month_{index}", ""))
            rent_svc.parse_month(month)
            items.append({
                "fingerprint": str(line["fingerprint"]), "booked_on": date.fromisoformat(line["booked_on"]),
                "amount_cents": int(line["amount_cents"]), "label": str(line["label"]),
                "tenant_id": tenant_id, "month": month,
            })
        except (ValueError, KeyError, TypeError):
            continue
    if not items:
        return _page(request, session, user, error="Cochez au moins un virement avec son locataire.", status_code=400)
    done, errors = bank.record(session, user.id, items)
    message = f"{done} paiement{'s' if done > 1 else ''} enregistré{'s' if done > 1 else ''}."
    return _page(request, session, user, message=message, error="\n".join(errors) or None)
