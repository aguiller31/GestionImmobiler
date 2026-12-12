from datetime import date

import pytest

from app.models import Contact, ContactKind, Interaction, MailAccount, RentMailing
from app.services import rent as rent_svc
from app.services import rent_mail
from app.services.properties import create_property, parse_property_form
from app.services.simple_pdf import Line, render
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


class FakeSMTP:
    sent = []

    def __init__(self, host, port):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def login(self, user, password):
        pass

    def send_message(self, message):
        FakeSMTP.sent.append(message)


@pytest.fixture
def lease(session):
    FakeSMTP.sent = []
    owner = create_user(session, "Claire Martin")
    owner.postal_address = "3 rue des Lilas, 31000 Toulouse"
    session.add(MailAccount(user_id=owner.id, label="Perso", username="claire@gmail.com", app_password="x"))
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    contact = Contact(display_name="Léa Petit", user_id=owner.id, kind=ContactKind.PERSON)
    session.add(contact)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "email": "lea@exemple.fr", "rent_cents": 52000, "charges_cents": 4000,
        "deposit_cents": 52000, "lease_start": date(2026, 1, 1), "rent_due_day": 5,
        "rent_tracking_since": date(2026, 1, 1), "contact_id": contact.id,
    })
    return owner, property_, tenant


def test_pdf_is_valid_and_keeps_accents():
    pdf = render([Line("Quittance de loyer", size=18, bold=True), Line("Période : décembre — 560,00 €")])
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert "décembre".encode("cp1252") in pdf
    assert b"\x80" in pdf  # € in WinAnsi
    long = render([Line("mot " * 2000)])
    assert long.count(b"/Type /Page ") >= 2


def test_receipt_pdf_download_and_send(client_for, lease, session):
    owner, property_, tenant = lease
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    client = client_for(owner)
    pdf = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/receipts/2026-03/pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"

    row = rent_mail.send_receipt(session, owner, property_, tenant, "2026-03", smtp_factory=FakeSMTP)
    message = FakeSMTP.sent[0]
    assert message["To"] == "lea@exemple.fr"
    assert "Quittance de loyer" in message["Subject"]
    attachment = next(message.iter_attachments())
    assert attachment.get_filename() == "quittance-2026-03.pdf"
    assert attachment.get_content().startswith(b"%PDF")
    assert row.kind == "receipt"
    interaction = session.exec(select(Interaction)).one()
    assert interaction.direction == "outgoing"
    assert interaction.external_id == message["Message-ID"]
    page = client.get(f"/properties/{property_.id}")
    assert "Renvoyer par e-mail" in page.text


def test_no_receipt_for_unpaid_month(lease, session):
    owner, property_, tenant = lease
    with pytest.raises(LookupError):
        rent_mail.send_receipt(session, owner, property_, tenant, "2026-04", smtp_factory=FakeSMTP)


def test_notice_month_and_sending(lease, session):
    owner, property_, tenant = lease
    assert rent_mail.next_notice_month(tenant, date(2026, 3, 2)) == "2026-03"
    assert rent_mail.next_notice_month(tenant, date(2026, 3, 6)) == "2026-04"
    assert rent_mail.next_notice_month(tenant, date(2026, 12, 20)) == "2027-01"
    rent_mail.send_notice(session, owner, property_, tenant, "2026-04", smtp_factory=FakeSMTP)
    assert "Avis d’échéance" in FakeSMTP.sent[0]["Subject"]
    assert "05/04/2026" in FakeSMTP.sent[0].get_body().get_content()


def test_automatic_sending_is_idempotent(lease, session):
    owner, property_, tenant = lease
    tenant.auto_notice = tenant.auto_receipt = True
    session.add(tenant)
    session.commit()
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    summary = rent_mail.run_automatic(session, today=date(2026, 3, 30), smtp_factory=FakeSMTP)
    kinds = sorted((row.kind, row.month) for row in session.exec(select(RentMailing)).all())
    assert kinds == [("notice", "2026-04"), ("receipt", "2026-03")]
    assert summary["sent"] == 2
    again = rent_mail.run_automatic(session, today=date(2026, 3, 31), smtp_factory=FakeSMTP)
    assert again["sent"] == 0
    # Too early for the next notice.
    assert rent_mail.run_automatic(session, today=date(2026, 4, 10), smtp_factory=FakeSMTP)["sent"] == 0


def test_tenant_form_saves_automatic_flags(client_for, lease, session):
    owner, property_, tenant = lease
    client = client_for(owner)
    response = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/edit", data={
        "name": "Léa Petit", "email": "lea@exemple.fr", "rent": "520", "charges": "40", "deposit": "520",
        "lease_start": "2026-01-01", "rent_due_day": "5", "rent_tracking_since": "2026-01",
        "auto_notice": "1",
    })
    assert response.status_code in (200, 303)
    session.refresh(tenant)
    assert tenant.auto_notice and not tenant.auto_receipt


def test_reminders_list_overdue_months_and_are_sent(client_for, lease, session):
    owner, property_, tenant = lease
    today = date(2026, 3, 20)
    data = rent_mail.reminder_data(session, property_, tenant, owner, today)
    assert [entry["month"] for entry in data["months"]] == ["2026-01", "2026-02", "2026-03"]
    # January, the first month, was due at signing with the deposit.
    assert data["total_cents"] == 3 * 56000 + 52000 and data["months"][0]["due_date"] == date(2026, 1, 1)
    pdf = rent_mail.reminder_pdf("formal", data)
    assert pdf.startswith(b"%PDF") and b"Mise en demeure" in pdf
    row = rent_mail.send_reminder(session, owner, property_, tenant, "reminder", smtp_factory=FakeSMTP)
    assert row.kind == "reminder"
    assert "Rappel" in FakeSMTP.sent[-1]["Subject"]
    client = client_for(owner)
    page = client.get(f"/properties/{property_.id}")
    assert "impayés" in page.text and "Mise en demeure (PDF" in page.text
    assert client.get(f"/properties/{property_.id}/tenants/{tenant.id}/reminders/formal/pdf").headers["content-type"] == "application/pdf"
    assert client.get(f"/properties/{property_.id}/tenants/{tenant.id}/reminders/other/pdf").status_code == 404


def test_no_reminder_when_everything_is_paid(lease, session):
    owner, property_, tenant = lease
    for month in ("2026-01", "2026-02", "2026-03"):
        rent_svc.set_payment(session, tenant, month, True, owner.id, today=date(2026, 3, 20))
    with pytest.raises(LookupError):
        rent_mail.reminder_data(session, property_, tenant, owner, date(2026, 3, 20))


def test_parking_receipt_names_the_space_and_the_code_civil(client_for, lease, session):
    owner, home, _ = lease
    values = parse_property_form({"kind": "parking", "name": "Place 12", "address": "5 rue Bayard, Toulouse",
                                  "lot": "112", "floor": "-1"}, owner, session)
    parking = create_property(session, owner.id, values)
    tenant = save_tenant(session, parking.id, {
        "name": "Marc Durand", "rent_cents": 8000, "charges_cents": 0, "deposit_cents": 0,
        "lease_start": date(2026, 1, 1), "rent_tracking_since": date(2026, 1, 1),
    })
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    page = client_for(owner).get(f"/properties/{parking.id}/tenants/{tenant.id}/receipts/2026-03").text
    assert "Emplacement loué" in page and "Logement loué" not in page
    assert "bailleur de l’emplacement de stationnement désigné ci-dessus" in page
    assert "Loyer de l’emplacement" in page and "1709" in page and "niveau -1" in page
    data = rent_mail.receipt_data(session, parking, tenant, "2026-03", owner)
    pdf = rent_mail.receipt_pdf(data)
    assert "Emplacement loué".encode("cp1252") in pdf and b"Code civil" in pdf
    assert b"article 21" not in pdf
    home_data = rent_mail.notice_data(home, _, "2026-03", owner)
    assert "Logement loué".encode("cp1252") in rent_mail.notice_pdf(home_data)
