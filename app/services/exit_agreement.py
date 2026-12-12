"""« Protocole de fin de location »: one document, signed by the landlord and the tenant, that
records the end of a lease agreed before the end of the notice, the keys, badges and remotes
handed back, the rent of the last month in proportion to the days (and the refund of what was
paid beyond them), the return of the security deposit, and, if wanted, that the accounts are
settled.

Ending a contract earlier by agreement of both parties is allowed by article 1193 of the Code
civil (a contract is revoked by mutual consent). For a home, article 15 of the loi du 6 juillet
1989 makes the tenant owe the rent of the whole notice: the landlord accepting a shorter one
waives that remainder. A parking space or a cellar rented on its own follows its contract and the
Code civil, not the deadlines of article 22 of the 1989 law.
"""

from __future__ import annotations

import calendar
from datetime import date

from sqlmodel import Session, select

from app.models import AccessItem, Property, RentPayment, Tenant, User
from app.services import access_items as access_svc
from app.services import deposit as deposit_svc
from app.services import lease_doc
from app.services import rent as rent_svc
from app.services import signature as signature_svc
from app.services.charges import parse_amount
from app.services.identity import display_name, landlord_lines, tenant_address

PAYMENT_METHODS = ("virement bancaire", "chèque", "espèces")


def _fr(day: date | None) -> str:
    return day.strftime("%d/%m/%Y") if day else "…"


def _euros(cents: int) -> str:
    whole, rest = divmod(abs(cents), 100)
    return ("-" if cents < 0 else "") + f"{whole:,}".replace(",", " ") + f",{rest:02d} €"


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def notice_months(property_: Property, tenant: Tenant) -> int:
    """Usual notice of a tenant leaving: one month for a parking space (most contracts), a
    furnished home, a mobility or student lease; three months for an unfurnished home (one in a
    « zone tendue », to be typed by hand)."""
    if lease_doc.is_standalone(property_):
        return 1
    options = lease_doc.stored(tenant)
    furnished = options.get("furnished")
    if furnished is None:
        furnished = lease_doc.load_options(property_, tenant).get("furnished")
    if furnished or options.get("duration") in ("mob", "9m"):
        return 1
    return 3


def tenant_items(session: Session, property_id: int, tenant_id: int) -> list[AccessItem]:
    return list(session.exec(select(AccessItem).where(AccessItem.property_id == property_id,
                                                      AccessItem.tenant_id == tenant_id)
                             .order_by(AccessItem.kind, AccessItem.id)).all())


def defaults(session: Session, property_: Property, tenant: Tenant, today: date | None = None) -> dict:
    today = today or date.today()
    notice = tenant.notice_date
    end = tenant.lease_end or tenant.deposit_keys_returned or today
    return {
        "notice_date": notice,
        "notice_end": _add_months(notice, notice_months(property_, tenant)) if notice else None,
        "end_date": end,
        "paid_cents": None,  # None: what the rent follow-up recorded for the last month
        "deposit_cents": None,  # None: the deposit statement's amount
        "method": PAYMENT_METHODS[0],
        "paid_on": tenant.deposit_returned_on,
        "place": "",
        "waive": True,
        "settled": True,
        "items": [item.id for item in tenant_items(session, property_.id, tenant.id)],
    }


def parse_form(form, base: dict) -> dict:
    """Values typed in the form; empty fields fall back to ``base``."""
    def day(key: str, label: str) -> date | None:
        raw = str(form.get(key, "") or "").strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"Date invalide : {label}.") from exc

    def amount(key: str, label: str) -> int | None:
        raw = str(form.get(key, "") or "").strip()
        if not raw:
            return None
        cents = parse_amount(raw, label)
        if cents < 0:
            raise ValueError(f"Le montant « {label} » doit être positif.")
        return cents

    values = dict(base)
    values["notice_date"] = day("notice_date", "date du préavis")
    values["notice_end"] = day("notice_end", "fin normale du préavis")
    values["end_date"] = day("end_date", "date de fin convenue") or base["end_date"]
    values["paid_cents"] = amount("paid", "loyer payé pour le dernier mois")
    values["deposit_cents"] = amount("deposit", "dépôt restitué")
    method = str(form.get("method", "") or "").strip()[:60]
    values["method"] = method or PAYMENT_METHODS[0]
    values["paid_on"] = day("paid_on", "date du versement")
    values["place"] = str(form.get("place", "") or "").strip()[:80]
    values["waive"] = str(form.get("waive", "")) == "1"
    values["settled"] = str(form.get("settled", "")) == "1"
    allowed = set(base["items"])
    values["items"] = [int(raw) for raw in form.getlist("item") if str(raw).isdigit() and int(raw) in allowed] \
        if hasattr(form, "getlist") else base["items"]
    if values["notice_date"] and values["end_date"] < values["notice_date"]:
        raise ValueError("La date de fin convenue ne peut pas précéder la date du préavis.")
    return values


def last_month(tenant: Tenant, end: date) -> dict:
    """Rent and charges due for the month of ``end`` in proportion to the days of the lease in it."""
    days_in_month = calendar.monthrange(end.year, end.month)[1]
    same_month = (tenant.lease_start.year, tenant.lease_start.month) == (end.year, end.month)
    days = end.day - (tenant.lease_start.day if same_month else 1) + 1

    def share(cents: int) -> int:
        return (cents * days * 2 + days_in_month) // (days_in_month * 2)  # rounded half up

    rent, charges = share(tenant.rent_cents), share(tenant.charges_cents or 0)
    return {"month": rent_svc.month_key(end), "label": rent_svc.month_label(date(end.year, end.month, 1)),
            "days": days, "days_in_month": days_in_month, "full": days >= days_in_month,
            "rent": rent, "charges": charges, "due": rent + charges,
            "monthly": tenant.rent_cents + (tenant.charges_cents or 0)}


def compute(session: Session, property_: Property, tenant: Tenant, values: dict) -> dict:
    end = values["end_date"]
    period = last_month(tenant, end)
    rows = {row.month: row for row in session.exec(
        select(RentPayment).where(RentPayment.tenant_id == tenant.id, RentPayment.month >= period["month"])).all()}
    recorded = rent_svc.received_amount(rows.get(period["month"]), tenant)
    paid = values["paid_cents"] if values["paid_cents"] is not None else recorded
    later = sum(rent_svc.received_amount(row, tenant) for month, row in rows.items() if month > period["month"])
    rent_balance = paid + later - period["due"]  # > 0: to refund; < 0: still owed by the tenant

    deductions = deposit_svc.saved_deductions(tenant) if tenant.deposit_deductions is not None \
        else deposit_svc.suggested_deductions(session, tenant)
    statement = deposit_svc.statement(tenant, deductions, tenant.deposit_conform, end, values["paid_on"],
                                      standalone=lease_doc.is_standalone(property_))
    deposit_back = values["deposit_cents"] if values["deposit_cents"] is not None else statement["refund_cents"]

    chosen = set(values["items"])
    items = [{"item": item, "kind": access_svc.KINDS.get(item.kind, item.kind),
              "returned_on": item.returned_on or end}
             for item in tenant_items(session, property_.id, tenant.id) if item.id in chosen]
    total = max(0, rent_balance) + deposit_back
    owed = max(0, -rent_balance)
    return {
        "values": values, "period": period, "paid_cents": paid, "recorded_cents": recorded,
        "later_cents": later, "rent_balance_cents": rent_balance,
        "deposit": statement, "deposit_paid_cents": tenant.deposit_cents or 0, "deposit_back_cents": deposit_back,
        "deposit_withheld_cents": max(0, (tenant.deposit_cents or 0) - deposit_back),
        "items": items, "total_cents": max(0, total - owed), "owed_cents": max(0, owed - total),
        "standalone": lease_doc.is_standalone(property_),
        "early": bool(values["notice_end"] and end < values["notice_end"]),
    }


def apply(session: Session, property_: Property, tenant: Tenant, values: dict) -> None:
    """Record the agreed end on the lease: end and notice dates, the items handed back, the day
    the keys came back (for the deposit). The last month is then followed in proportion."""
    end = values["end_date"]
    tenant.lease_end = end
    if values["notice_date"]:
        tenant.notice_date = values["notice_date"]
    tenant.deposit_keys_returned = end
    if values["paid_on"] and values["deposit_cents"] is not None:
        tenant.deposit_returned_on = values["paid_on"]
    session.add(tenant)
    chosen = set(values["items"])
    for item in tenant_items(session, property_.id, tenant.id):
        if item.id in chosen and item.returned_on is None:
            item.returned_on = end
            session.add(item)
    from app.services.guarantees import follow_lease  # noqa: PLC0415

    follow_lease(session, tenant, commit=False)
    session.commit()


def filename(tenant: Tenant) -> str:
    return f"protocole-fin-de-location-{tenant.id}.pdf"


def pdf(landlord: User, property_: Property, tenant: Tenant, data: dict) -> bytes:
    from app.services.simple_pdf import Line, render  # noqa: PLC0415

    v, period = data["values"], data["period"]
    what = ("de l’emplacement de stationnement" if getattr(property_.kind, "value", property_.kind) == "parking"
            else "de la cave" if data["standalone"] else "du logement")
    lines = [
        Line("Protocole de fin de location", size=16, bold=True, align="center"),
        Line(f"Location {what} situé{'e' if what == 'de la cave' else ''} {property_.address}", size=11, align="center"),
        Line("Entre les soussignés :", space_before=14),
        Line(f"Le bailleur : {', '.join([display_name(landlord, property_), *landlord_lines(landlord, property_)])}"),
        Line(f"Le locataire : {', '.join([tenant.name, *tenant_address(tenant, property_)])}"),
        Line(f"Contrat de location du {_fr(tenant.lease_start)}.", space_before=4),
        Line("1. Fin de la location", bold=True, space_before=12),
    ]
    if v["notice_date"]:
        notice = f"Le locataire a donné congé le {_fr(v['notice_date'])}"
        notice += (f" ; le préavis devait prendre fin le {_fr(v['notice_end'])}." if v["notice_end"] else ".")
        lines.append(Line(notice))
    if data["early"]:
        lines.append(Line(
            f"Les parties conviennent d’un commun accord de mettre fin à la location le {_fr(v['end_date'])}, "
            "avant le terme du préavis (article 1193 du Code civil)."
            + ("" if data["standalone"] else " Le bailleur accepte ainsi de réduire le préavis prévu par "
               "l’article 15 de la loi du 6 juillet 1989.")))
        if v["waive"]:
            lines.append(Line("Le loyer et les charges ne sont dus que jusqu’à cette date : le bailleur renonce "
                              "à toute somme au titre de la période de préavis restant à courir, et le locataire "
                              "à toute occupation au-delà."))
    else:
        lines.append(Line(f"La location prend fin le {_fr(v['end_date'])}, date de la remise des clés."))

    lines.append(Line("2. Restitution des clés, badges et télécommandes", bold=True, space_before=12))
    if data["items"]:
        lines.append(Line("Le bailleur reconnaît avoir reçu du locataire :"))
        for row in data["items"]:
            item = row["item"]
            detail = f" ({item.label})" if item.label else ""
            lines.append(Line(f"• {item.quantity} × {row['kind']}{detail} — remis le {_fr(row['returned_on'])}"))
    else:
        lines.append(Line(f"Le locataire a remis l’ensemble des clés et moyens d’accès le {_fr(v['end_date'])}."))

    lines.append(Line(f"3. Loyer du dernier mois ({period['label']})", bold=True, space_before=12))
    if period["full"]:
        lines.append(Line(f"Le mois est dû en entier : {_euros(period['due'])}."))
    else:
        lines.append(Line(
            f"Dû au prorata : {_euros(period['monthly'])} × {period['days']}/{period['days_in_month']} jours "
            f"= {_euros(period['due'])}" + (f" (dont {_euros(period['charges'])} de charges)." if period["charges"] else ".")))
    lines.append(Line(f"Déjà payé pour ce mois : {_euros(data['paid_cents'])}."
                      + (f" Payé pour les mois suivants : {_euros(data['later_cents'])}." if data["later_cents"] else "")))
    balance = data["rent_balance_cents"]
    if balance > 0:
        lines.append(Line(f"Trop-perçu remboursé au locataire : {_euros(balance)}.", bold=True))
    elif balance < 0:
        lines.append(Line(f"Reste dû par le locataire : {_euros(-balance)}.", bold=True))
    else:
        lines.append(Line("Aucune somme n’est due de part ni d’autre au titre du loyer.", bold=True))

    lines.append(Line("4. Dépôt de garantie", bold=True, space_before=12))
    lines.append(Line(f"Dépôt versé à l’entrée : {_euros(data['deposit_paid_cents'])}."))
    deductions = data["deposit"]["deductions"]
    if data["deposit_withheld_cents"]:
        if deductions:
            lines += [Line(f"• Retenue : {line['label']} : {_euros(line['cents'])}") for line in deductions]
        lines.append(Line(f"Total retenu : {_euros(data['deposit_withheld_cents'])}."))
    lines.append(Line(f"Dépôt restitué : {_euros(data['deposit_back_cents'])}.", bold=True))

    lines.append(Line("5. Règlement", bold=True, space_before=12))
    if data["total_cents"]:
        paid = f" par {v['method']}" + (f" le {_fr(v['paid_on'])}" if v["paid_on"] else "")
        lines.append(Line(f"Le bailleur verse au locataire {_euros(data['total_cents'])}{paid}.", bold=True))
    elif data["owed_cents"]:
        lines.append(Line(f"Le locataire reste devoir au bailleur {_euros(data['owed_cents'])}.", bold=True))
    else:
        lines.append(Line("Aucune somme n’est due de part ni d’autre."))
    if v["settled"]:
        lines.append(Line("Sous réserve de ce versement, les parties reconnaissent que leurs comptes au titre de "
                          "cette location sont définitivement soldés et renoncent à toute réclamation "
                          "l’une envers l’autre à ce titre.", space_before=4))

    place = f"Fait à {v['place']}, le " if v["place"] else "Fait le "
    lines += [
        Line(place + date.today().strftime("%d/%m/%Y") + ", en deux exemplaires originaux.", space_before=16),
    ]
    signed = signature_svc.pdf_lines(landlord)
    lines += [Line("Le bailleur", bold=True, space_before=12), *signed] if signed else [
        Line("Le bailleur (« Lu et approuvé », signature)", bold=True, space_before=12), Line("", space_before=36)]
    lines += [
        Line("Le locataire (« Lu et approuvé », signature)", bold=True, space_before=12),
        Line("", space_before=48),
    ]
    return render(lines, title=f"Protocole de fin de location — {tenant.name}")
