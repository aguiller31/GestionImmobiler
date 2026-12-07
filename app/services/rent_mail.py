"""Payment notices (avis d'échéance) and rent receipts (quittances) as PDF, sent by e-mail
on request or automatically, with a history of what was sent.

The automatic sending (opt-in per lease) runs once an hour and is idempotent: a notice is sent
in the week before the due date, a receipt once the month is fully paid (last three months).
"""

from __future__ import annotations

import calendar
import logging
import threading
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app.models import (
    Interaction,
    MemberRole,
    Property,
    PropertyMember,
    RentMailing,
    RentPayment,
    Tenant,
    User,
)
from app.services import mailer
from app.services import rent as rent_svc
from app.services.simple_pdf import Line, render
from app.services.tenancy import is_tenant_current

logger = logging.getLogger(__name__)

NOTICE_DAYS_BEFORE = 7
RECEIPT_MONTHS_BACK = 3


def _euros(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(cents), 100)
    return f"{sign}{whole:,}".replace(",", " ") + f",{rest:02d} €"


def _fr(day: date) -> str:
    return day.strftime("%d/%m/%Y")


def _last_day(first: date) -> date:
    return date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])


# ------------------------------------------------------------------- receipts


def receipt_data(session: Session, property_: Property, tenant: Tenant, month: str, landlord: User) -> dict:
    """Everything a receipt shows. LookupError when nothing was received that month."""
    first_day = rent_svc.parse_month(month)
    payment = session.exec(
        select(RentPayment).where(RentPayment.tenant_id == tenant.id, RentPayment.month == month)
    ).first()
    received = rent_svc.received_amount(payment, tenant)
    if payment is None or received == 0:
        raise LookupError(
            "Aucun paiement n’est enregistré pour ce mois : cochez-le ou saisissez le montant reçu d’abord."
        )
    rent_cents, charges_cents = rent_svc.paid_amounts(payment, tenant)
    due_rent, due_charges = rent_svc.due_amounts(payment, tenant)
    return {
        "property": property_, "tenant": tenant, "payment": payment, "landlord": landlord,
        "month": month, "month_label": rent_svc.month_label(first_day),
        "first_day": first_day, "last_day": _last_day(first_day),
        "rent_cents": rent_cents, "charges_cents": charges_cents,
        # A receipt (quittance) is only for a fully paid month; otherwise a "reçu".
        "partial": received < due_rent + due_charges,
        "due_cents": due_rent + due_charges,
        "remaining_cents": due_rent + due_charges - received,
        "issued_on": date.today(),
    }


def _parties(landlord: User, tenant: Tenant, property_: Property) -> list[Line]:
    address = (landlord.postal_address or "").strip()
    return [
        Line("Bailleur", bold=True, space_before=14),
        Line(landlord.name),
        *([Line(address)] if address else []),
        Line("Locataire", bold=True, space_before=10),
        Line(tenant.name),
        Line("Logement loué", bold=True, space_before=10),
        Line(property_.address + (f" — lot {property_.lot}" if getattr(property_, "lot", None) else "")),
    ]


def receipt_pdf(data: dict) -> bytes:
    landlord, tenant, property_ = data["landlord"], data["tenant"], data["property"]
    title = "Reçu de paiement partiel" if data["partial"] else "Quittance de loyer"
    total = data["rent_cents"] + data["charges_cents"]
    period = f"du {_fr(data['first_day'])} au {_fr(data['last_day'])}"
    lines = [
        Line(title, size=18, bold=True),
        Line(f"Période : {data['month_label']} ({period})", size=11),
        *_parties(landlord, tenant, property_),
        Line("Détail", bold=True, space_before=14),
        Line(f"Loyer hors charges : {_euros(data['rent_cents'])}"),
        Line(f"Provision pour charges : {_euros(data['charges_cents'])}"),
        Line(f"Total reçu : {_euros(total)}", bold=True),
    ]
    if data["partial"]:
        lines += [
            Line(f"Montant dû pour le mois : {_euros(data['due_cents'])}"),
            Line(f"Reste à payer : {_euros(data['remaining_cents'])}", bold=True),
            Line(
                f"Je soussigné(e) {landlord.name}, bailleur du logement désigné ci-dessus, déclare avoir reçu de "
                f"{tenant.name} la somme de {_euros(total)}, à valoir sur le loyer et les charges de la période "
                f"{period}, dont le montant total est de {_euros(data['due_cents'])}. Ce reçu ne vaut pas quittance.",
                space_before=14,
            ),
        ]
    else:
        lines.append(Line(
            f"Je soussigné(e) {landlord.name}, bailleur du logement désigné ci-dessus, déclare avoir reçu de "
            f"{tenant.name} la somme de {_euros(total)} au titre du loyer et des charges pour la période {period}, "
            "et lui en donne quittance, sous réserve de tous mes droits.",
            space_before=14,
        ))
    lines += [
        Line(f"Fait le {_fr(data['issued_on'])}", space_before=18),
        Line(landlord.name, bold=True),
        Line(
            "Cette quittance annule tous les reçus qui auraient pu être établis précédemment en cas de paiement "
            "partiel du montant ci-dessus. Elle est délivrée gratuitement (loi du 6 juillet 1989, article 21).",
            size=8.5, space_before=24,
        ),
    ]
    return render(lines, title=f"{title} {data['month_label']}")


# -------------------------------------------------------------------- notices


def notice_data(property_: Property, tenant: Tenant, month: str, landlord: User) -> dict:
    first_day = rent_svc.parse_month(month)
    due_day = tenant.rent_due_day or 1
    return {
        "property": property_, "tenant": tenant, "landlord": landlord, "month": month,
        "month_label": rent_svc.month_label(first_day), "first_day": first_day, "last_day": _last_day(first_day),
        "due_date": rent_svc.due_date(first_day, due_day),
        "rent_cents": tenant.rent_cents, "charges_cents": tenant.charges_cents,
        "issued_on": date.today(),
    }


def notice_pdf(data: dict) -> bytes:
    landlord, tenant, property_ = data["landlord"], data["tenant"], data["property"]
    total = data["rent_cents"] + data["charges_cents"]
    lines = [
        Line("Avis d’échéance", size=18, bold=True),
        Line(f"Période : {data['month_label']} (du {_fr(data['first_day'])} au {_fr(data['last_day'])})", size=11),
        *_parties(landlord, tenant, property_),
        Line("Montant à payer", bold=True, space_before=14),
        Line(f"Loyer hors charges : {_euros(data['rent_cents'])}"),
        Line(f"Provision pour charges : {_euros(data['charges_cents'])}"),
        Line(f"Total à payer avant le {_fr(data['due_date'])} : {_euros(total)}", bold=True),
        Line(
            "Merci d’effectuer votre règlement à l’échéance. Ce document n’est pas une quittance : "
            "la quittance vous sera remise une fois le paiement reçu.",
            space_before=14,
        ),
        Line(f"Établi le {_fr(data['issued_on'])}", space_before=18),
        Line(landlord.name, bold=True),
    ]
    return render(lines, title=f"Avis d’échéance {data['month_label']}")


# -------------------------------------------------------------------- sending


def history(session: Session, tenant_ids: list[int]) -> dict[int, list[RentMailing]]:
    if not tenant_ids:
        return {}
    rows = session.exec(
        select(RentMailing).where(RentMailing.tenant_id.in_(tenant_ids)).order_by(RentMailing.sent_at.desc())
    ).all()
    result: dict[int, list[RentMailing]] = {}
    for row in rows:
        result.setdefault(row.tenant_id, []).append(row)
    return result


def already_sent(session: Session, tenant_id: int, month: str, kind: str) -> bool:
    return session.exec(
        select(RentMailing.id).where(
            RentMailing.tenant_id == tenant_id, RentMailing.month == month, RentMailing.kind == kind
        ).limit(1)
    ).first() is not None


def _deliver(
    session: Session, sender: User, tenant: Tenant, property_: Property, month: str, kind: str,
    subject: str, body: str, attachment: tuple[str, bytes], automatic: bool, timeout: int, smtp_factory,
) -> RentMailing:
    if not tenant.email:
        raise ValueError(f"Aucune adresse e-mail pour {tenant.name} : ajoutez-la sur le bail.")
    message = mailer.send_as_user(
        session, sender, [tenant.email], subject, body, [attachment], timeout=timeout, smtp_factory=smtp_factory
    )
    row = RentMailing(tenant_id=tenant.id, month=month, kind=kind, recipient=tenant.email,
                      sent_by=sender.id, automatic=automatic)
    session.add(row)
    if tenant.contact_id:  # in the contact's exchanges; the next Gmail sync recognises it
        account = mailer.user_account(session, sender.id)
        session.add(Interaction(
            contact_id=tenant.contact_id, property_id=property_.id, kind="email", direction="outgoing",
            occurred_at=datetime.utcnow(), subject=subject, source="gmail",
            external_id=message["Message-ID"], has_attachments=True,
            mail_account_id=account.id if account else None, created_by=sender.id,
        ))
    session.commit()
    return row


def send_receipt(
    session: Session, sender: User, property_: Property, tenant: Tenant, month: str,
    automatic: bool = False, timeout: int = 30, smtp_factory=None,
) -> RentMailing:
    data = receipt_data(session, property_, tenant, month, sender)
    word = "Reçu" if data["partial"] else "Quittance"
    subject = f"{word} de loyer — {data['month_label']} — {property_.name}"
    body = (
        f"Bonjour,\n\nVous trouverez ci-joint {'le reçu' if data['partial'] else 'la quittance'} de loyer "
        f"pour {data['month_label']} ({_euros(data['rent_cents'] + data['charges_cents'])} reçus).\n\n"
        f"Bien cordialement,\n{sender.name}\n"
    )
    name = f"{word.lower()}-{month}.pdf".replace("ç", "c")
    return _deliver(session, sender, tenant, property_, month, "receipt", subject, body,
                    (name, receipt_pdf(data)), automatic, timeout, smtp_factory)


def send_notice(
    session: Session, sender: User, property_: Property, tenant: Tenant, month: str,
    automatic: bool = False, timeout: int = 30, smtp_factory=None,
) -> RentMailing:
    data = notice_data(property_, tenant, month, sender)
    total = data["rent_cents"] + data["charges_cents"]
    subject = f"Avis d’échéance — {data['month_label']} — {property_.name}"
    body = (
        f"Bonjour,\n\nVoici l’avis d’échéance de {data['month_label']} : {_euros(total)} "
        f"(loyer et charges) à régler avant le {_fr(data['due_date'])}.\n\n"
        f"Bien cordialement,\n{sender.name}\n"
    )
    return _deliver(session, sender, tenant, property_, month, "notice", subject, body,
                    (f"avis-echeance-{month}.pdf", notice_pdf(data)), automatic, timeout, smtp_factory)


def next_notice_month(tenant: Tenant, today: date) -> str:
    """The month whose due date comes next (this month if its due date is still ahead)."""
    first = date(today.year, today.month, 1)
    if rent_svc.due_date(first, tenant.rent_due_day or 1) < today:
        first = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return rent_svc.month_key(first)


# ------------------------------------------------------------- automatic


def _sender(session: Session, property_id: int) -> User | None:
    """The first owner of the property who has a mail account."""
    owners = session.exec(
        select(User).join(PropertyMember, PropertyMember.user_id == User.id).where(
            PropertyMember.property_id == property_id, PropertyMember.role == MemberRole.OWNER
        ).order_by(User.id)
    ).all()
    return next((user for user in owners if mailer.user_account(session, user.id)), None)


def run_automatic(session: Session, today: date | None = None, timeout: int = 30, smtp_factory=None) -> dict:
    today = today or date.today()
    summary = {"sent": 0, "errors": []}
    tenants = session.exec(
        select(Tenant).where((Tenant.auto_notice == True) | (Tenant.auto_receipt == True))  # noqa: E712
    ).all()
    for tenant in tenants:
        if not tenant.email or not tenant.rent_due_day or not is_tenant_current(tenant, today):
            continue
        property_ = session.get(Property, tenant.property_id)
        sender = _sender(session, tenant.property_id)
        if property_ is None or sender is None:
            continue
        jobs = []
        if tenant.auto_notice:
            month = next_notice_month(tenant, today)
            due = rent_svc.due_date(rent_svc.parse_month(month), tenant.rent_due_day)
            if due - timedelta(days=NOTICE_DAYS_BEFORE) <= today and not already_sent(session, tenant.id, month, "notice"):
                jobs.append((send_notice, month))
        if tenant.auto_receipt:
            since = tenant.rent_tracking_since or tenant.lease_start
            for back in range(RECEIPT_MONTHS_BACK):
                year, index = divmod(today.year * 12 + today.month - 1 - back, 12)
                first = date(year, index + 1, 1)
                month = rent_svc.month_key(first)
                if since and first < date(since.year, since.month, 1):
                    continue
                payment = session.exec(
                    select(RentPayment).where(RentPayment.tenant_id == tenant.id, RentPayment.month == month)
                ).first()
                received = rent_svc.received_amount(payment, tenant)
                due = sum(rent_svc.due_amounts(payment, tenant))
                if payment is not None and received and received >= due and not already_sent(
                    session, tenant.id, month, "receipt"
                ):
                    jobs.append((send_receipt, month))
        for job, month in jobs:
            try:
                job(session, sender, property_, tenant, month, automatic=True, timeout=timeout,
                    smtp_factory=smtp_factory)
                summary["sent"] += 1
            except (ValueError, LookupError) as exc:
                session.rollback()
                summary["errors"].append(f"{tenant.name} ({month}) : {exc}")
                logger.warning("automatic rent e-mail failed: %s", exc)
    return summary


_stop: threading.Event | None = None
_thread: threading.Thread | None = None


def start_rent_mail_scheduler(engine, config) -> None:
    global _stop, _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop = threading.Event()
    stop = _stop

    def loop() -> None:
        while not stop.wait(3600):
            try:
                with Session(engine) as session:
                    run_automatic(session, timeout=config.mail_timeout_sec)
            except Exception:
                logger.exception("automatic rent e-mails failed")

    _thread = threading.Thread(target=loop, name="rent-mail", daemon=True)
    _thread.start()


def stop_rent_mail_scheduler() -> None:
    global _stop, _thread
    if _stop is not None:
        _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
    _stop = _thread = None
