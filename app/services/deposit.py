"""Return of the security deposit at the end of a lease (article 22 of the loi du 6 juillet 1989).

Deadline: one month after the keys are handed back when the exit inspection matches the entry
one, two months otherwise. Late return: the tenant is owed 10 % of the monthly rent (without
charges) for each started month of delay. The statement lists the deductions (unpaid rent,
repairs with quotes or invoices, charges withheld) and the amount refunded.
"""

from __future__ import annotations

import json
from datetime import date

from sqlmodel import Session

from app.models import Property, Tenant, User
from app.services import rent as rent_svc
from app.services.charges import parse_amount
from app.services.identity import display_name, landlord_lines, tenant_address
from app.services import signature as signature_svc
from app.services.simple_pdf import Line, render

MAX_LINES = 12


def _add_months(day: date, months: int) -> date:
    import calendar

    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def deadline(keys_returned: date, conform: bool) -> date:
    return _add_months(keys_returned, 1 if conform else 2)


def late_months(due: date, returned: date) -> int:
    """Started months of delay between the deadline and the day it was (or will be) returned."""
    if returned <= due:
        return 0
    months = (returned.year - due.year) * 12 + returned.month - due.month
    if _add_months(due, months) < returned:
        months += 1
    return max(1, months)


def saved_deductions(tenant: Tenant) -> list[dict]:
    try:
        rows = json.loads(tenant.deposit_deductions or "[]")
    except ValueError:
        return []
    return [{"label": str(row.get("label", ""))[:200], "cents": int(row.get("cents", 0))} for row in rows][:MAX_LINES]


def suggested_deductions(session: Session, tenant: Tenant) -> list[dict]:
    """Unpaid rent of the lease, as a first line."""
    status = rent_svc.rent_status_for_tenants(session, [tenant]).get(tenant.id, {})
    unpaid = status.get("overdue_cents", 0)
    if unpaid:
        months = ", ".join(entry["label"] for entry in status["overdue"])
        return [{"label": f"Loyers et charges impayés ({months})"[:200], "cents": unpaid}]
    return []


def parse_form(form) -> dict:
    lines = []
    for index in range(MAX_LINES):
        label = str(form.get(f"label_{index}", "")).strip()[:200]
        raw = str(form.get(f"amount_{index}", "")).strip()
        if not label and not raw:
            continue
        if not label:
            raise ValueError(f"Ligne {index + 1} : indiquez le motif de la retenue.")
        cents = parse_amount(raw, f"montant de « {label} »") if raw else 0
        if cents < 0:
            raise ValueError(f"Ligne {index + 1} : le montant doit être positif.")
        lines.append({"label": label, "cents": cents})

    def day(key: str) -> date | None:
        raw = str(form.get(key, "")).strip()
        try:
            return date.fromisoformat(raw) if raw else None
        except ValueError as exc:
            raise ValueError("Date invalide.") from exc

    return {
        "deductions": lines,
        "conform": str(form.get("conform", "1")) == "1",
        "keys_returned": day("keys_returned"),
        "returned_on": day("returned_on"),
    }


def statement(tenant: Tenant, deductions: list[dict], conform: bool, keys_returned: date | None,
              returned_on: date | None, today: date | None = None, standalone: bool = False) -> dict:
    """``standalone``: a parking space or a cellar rented on its own follows its contract and
    the Code civil: no legal deadline nor late-return increase of article 22."""
    today = today or date.today()
    keys = keys_returned or tenant.lease_end
    due = deadline(keys, conform) if keys and not standalone else None
    paid_on = returned_on or today
    months = late_months(due, paid_on) if due else 0
    penalty = months * tenant.rent_cents // 10
    withheld = sum(line["cents"] for line in deductions)
    refund = tenant.deposit_cents - withheld
    return {
        "deposit_cents": tenant.deposit_cents,
        "deductions": deductions,
        "withheld_cents": withheld,
        "refund_cents": max(0, refund),
        "owed_by_tenant_cents": max(0, -refund),
        "keys_returned": keys,
        "conform": conform,
        "deadline": due,
        "late_months": months,
        "penalty_cents": penalty,
        "total_to_pay_cents": max(0, refund) + penalty,
        "returned_on": returned_on,
        "standalone": standalone,
    }


def save(session: Session, tenant: Tenant, values: dict) -> None:
    tenant.deposit_deductions = json.dumps(values["deductions"], ensure_ascii=False)
    tenant.deposit_conform = values["conform"]
    if values["keys_returned"]:
        tenant.lease_end = tenant.lease_end or values["keys_returned"]
    tenant.deposit_keys_returned = values["keys_returned"]
    tenant.deposit_returned_on = values["returned_on"]
    session.add(tenant)
    from app.services.guarantees import follow_lease  # noqa: PLC0415

    follow_lease(session, tenant, commit=False)  # the keys returned may have ended the lease
    session.commit()


def _euros(cents: int) -> str:
    whole, rest = divmod(abs(cents), 100)
    return ("-" if cents < 0 else "") + f"{whole:,}".replace(",", " ") + f",{rest:02d} €"


def statement_pdf(landlord: User, property_: Property, tenant: Tenant, data: dict) -> bytes:
    fr = lambda day: day.strftime("%d/%m/%Y") if day else "…"  # noqa: E731
    lines = [
        Line("Décompte de restitution du dépôt de garantie", size=16, bold=True, align="center"),
        Line(f"{property_.address}", size=11, align="center"),
        Line(f"Bailleur : {', '.join([display_name(landlord, property_), *landlord_lines(landlord, property_)])}", space_before=14),
        Line(f"Locataire : {', '.join([tenant.name, *tenant_address(tenant, property_)])}"),
        Line(f"Bail du {fr(tenant.lease_start)} au {fr(tenant.lease_end)} — clés remises le {fr(data['keys_returned'])}"),
        Line("Restitution selon les conditions du contrat de location (Code civil)." if data.get("standalone") else
             "État des lieux de sortie " + ("conforme à celui d’entrée : délai d’un mois."
                                            if data["conform"] else "différent de celui d’entrée : délai de deux mois.")
             + f" Restitution due au plus tard le {fr(data['deadline'])}."),
        Line(f"Dépôt de garantie versé : {_euros(data['deposit_cents'])}", bold=True, space_before=12),
    ]
    if data["deductions"]:
        lines.append(Line("Retenues (justificatifs joints : devis, factures, état des lieux) :", space_before=6))
        lines += [Line(f"• {line['label']} : {_euros(line['cents'])}") for line in data["deductions"]]
        lines.append(Line(f"Total des retenues : {_euros(data['withheld_cents'])}", bold=True))
    else:
        lines.append(Line("Aucune retenue.", space_before=6))
    if data["owed_by_tenant_cents"]:
        lines.append(Line(f"Reste dû par le locataire : {_euros(data['owed_by_tenant_cents'])}", bold=True, space_before=10))
    else:
        lines.append(Line(f"Montant restitué : {_euros(data['refund_cents'])}", bold=True, space_before=10))
    if data["penalty_cents"]:
        lines.append(Line(
            f"Majoration pour restitution tardive : {data['late_months']} mois × 10 % du loyer = "
            f"{_euros(data['penalty_cents'])}. Total versé : {_euros(data['total_to_pay_cents'])}.", space_before=4,
        ))
    if data["returned_on"]:
        lines.append(Line(f"Versé le {fr(data['returned_on'])}.", space_before=4))
    lines += [
        Line("Fait le " + date.today().strftime("%d/%m/%Y") + ".", space_before=18),
        Line("Le bailleur", space_before=6),
        *signature_svc.pdf_lines(landlord),
    ]
    return render(lines, title=f"Dépôt de garantie — {tenant.name}")
