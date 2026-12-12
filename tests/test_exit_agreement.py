"""« Protocole de fin de location »: early end by agreement, items handed back, last month in
proportion, deposit returned, signed by both parties (RENT-034)."""

from datetime import date, datetime

from pypdf import PdfReader
import io

from app.models import AccessItem, RentPayment, Tenant
from app.services import deposit as deposit_svc
from app.services import exit_agreement as exit_svc
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _parking(session):
    user = create_user(session, "Alice")
    values = parse_property_form({"kind": "parking", "name": "Box 12", "address": "3 rue du Parc, Toulouse"}, user, session)
    parking = create_property(session, user.id, values)
    tenant = Tenant(property_id=parking.id, name="Léa Fictive", rent_cents=9000, charges_cents=1000,
                    deposit_cents=9000, lease_start=date(2025, 3, 1), notice_date=date(2026, 11, 15))
    session.add(tenant)
    session.commit()
    session.add(AccessItem(property_id=parking.id, kind="badge", label="n° 42", quantity=1, tenant_id=tenant.id,
                           handed_on=date(2025, 3, 1)))
    session.add(AccessItem(property_id=parking.id, kind="remote", quantity=2, tenant_id=tenant.id))
    # December paid in full before the agreement.
    session.add(RentPayment(tenant_id=tenant.id, month="2026-12", is_paid=True, paid_at=datetime(2026, 12, 1),
                            rent_cents=9000, charges_cents=1000, received_cents=10000))
    session.commit()
    return user, parking, tenant


def _text(pdf: bytes) -> str:
    return " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def test_protocol_prorates_the_last_month_and_returns_the_deposit(session):
    user, parking, tenant = _parking(session)
    base = exit_svc.defaults(session, parking, tenant)
    assert base["notice_end"] == date(2026, 12, 15)  # a parking: one month
    values = exit_svc.parse_form(_Form({"end_date": "2026-12-10", "notice_date": "2026-11-15",
                                        "notice_end": "2026-12-15", "waive": "1", "settled": "1",
                                        "item": [str(i) for i in base["items"]], "place": "Toulouse"}), base)
    data = exit_svc.compute(session, parking, tenant, values)
    assert data["early"] and data["standalone"]
    assert data["period"]["days"] == 10 and data["period"]["due"] == 3226  # 100 € × 10/31
    assert data["rent_balance_cents"] == 10000 - 3226
    assert data["deposit_back_cents"] == 9000
    assert data["total_cents"] == 6774 + 9000 and not data["owed_cents"]
    assert len(data["items"]) == 2

    text = _text(exit_svc.pdf(user, parking, tenant, data))
    for needle in ("Protocole de fin de location", "emplacement de stationnement", "commun accord",
                   "10/12/2026", "article 1193", "Badge (n° 42)", "2 × Télécommande", "32,26 €",
                   "67,74 €", "Dépôt restitué : 90,00 €", "157,74 € par virement bancaire", "soldés", "Fait à Toulouse",
                   "Le locataire", "Lu et approuvé"):
        assert needle in text, needle
    assert "loi du 6 juillet 1989" not in text  # a parking follows the Code civil


def test_untick_an_item_amounts_typed_and_tenant_still_owing(session):
    user, parking, tenant = _parking(session)
    base = exit_svc.defaults(session, parking, tenant)
    values = exit_svc.parse_form(_Form({"end_date": "2026-12-31", "paid": "0", "deposit": "20",
                                        "item": [str(base["items"][0])]}), base)
    data = exit_svc.compute(session, parking, tenant, values)
    assert data["period"]["full"] and data["rent_balance_cents"] == -10000
    assert data["owed_cents"] == 10000 - 2000 and data["total_cents"] == 0
    assert len(data["items"]) == 1 and not data["early"]
    text = _text(exit_svc.pdf(user, parking, tenant, data))
    assert "reste devoir" in text and "soldés" not in text


def test_deposit_of_a_parking_has_no_1989_deadline(session):
    _user, _parking_, tenant = _parking(session)
    data = deposit_svc.statement(tenant, [], True, date(2026, 12, 10), date(2027, 6, 1), standalone=True)
    assert data["deadline"] is None and data["penalty_cents"] == 0
    housing = deposit_svc.statement(tenant, [], True, date(2026, 12, 10), date(2027, 6, 1))
    assert housing["deadline"] == date(2027, 1, 10) and housing["penalty_cents"] > 0


def test_protocol_page_pdf_and_recording_the_end(session, client_for):
    user, parking, tenant = _parking(session)
    client = client_for(user)
    url = f"/properties/{parking.id}/tenants/{tenant.id}/exit"
    page = client.get(url)
    assert page.status_code == 200 and "Protocole de fin de location" in page.text and "Badge" in page.text
    assert "Départ du locataire" in client.get(f"/properties/{parking.id}").text
    pdf = client.get(url + "/pdf?filled=1&end_date=2026-12-10&waive=1&settled=1")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    items = [item.id for item in exit_svc.tenant_items(session, parking.id, tenant.id)]
    response = client.post(url, data={"filled": "1", "end_date": "2026-12-10", "notice_date": "2026-11-15",
                                      "item": [str(items[0])], "action": "apply"}, follow_redirects=False)
    assert response.status_code == 303 and "saved=1" in response.headers["location"]
    assert "action=" not in response.headers["location"]
    session.refresh(tenant)
    assert tenant.lease_end == date(2026, 12, 10) and tenant.deposit_keys_returned == date(2026, 12, 10)
    returned = {item.id: item.returned_on for item in exit_svc.tenant_items(session, parking.id, tenant.id)}
    assert returned == {items[0]: date(2026, 12, 10), items[1]: None}
    bad = client.post(url, data={"filled": "1", "end_date": "2026-10-01", "notice_date": "2026-11-15",
                                 "action": "apply"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    # The drafts link is only kept when it points to Gmail.
    assert "evil.example" not in client.get(url + "?drafted=1&drafts_url=https://evil.example/").text


class _Form(dict):
    def get(self, key, default=None):
        value = super().get(key, default)
        return value[0] if isinstance(value, list) else value

    def getlist(self, key):
        value = super().get(key, [])
        return value if isinstance(value, list) else [value]
