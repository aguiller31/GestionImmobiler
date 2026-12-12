from datetime import date

import pytest

from app.models import BankTransaction, RentPayment
from app.services import bank
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select

CSV = """Compte courant;;;
Date opération;Libellé;Débit;Crédit
03/03/2026;VIR SEPA RECU DE MME LEA PETIT LOYER MARS;;560,00
04/03/2026;PRLV EDF;-82,10;
28/03/2026;VIR M DURAND;;1 200,00
"""

OFX = """OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260305<TRNAMT>560.00<NAME>VIR PETIT LEA</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260306<TRNAMT>-20.00<NAME>FRAIS</STMTTRN>
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


@pytest.fixture
def lease(session):
    owner = create_user(session, "Claire")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "rent_cents": 52000, "charges_cents": 4000, "deposit_cents": 0,
        "lease_start": date(2026, 1, 1), "rent_due_day": 5, "rent_tracking_since": date(2026, 1, 1),
    })
    return owner, property_, tenant


def test_csv_and_ofx_are_read():
    credits = bank.parse("releve.csv", CSV.encode("cp1252"))
    assert [(c.booked_on, c.amount_cents) for c in credits] == [(date(2026, 3, 3), 56000), (date(2026, 3, 28), 120000)]
    ofx = bank.parse("releve.ofx", OFX.encode())
    assert [(c.booked_on, c.amount_cents, c.label) for c in ofx] == [(date(2026, 3, 5), 56000, "VIR PETIT LEA")]
    assert bank._amount("1.234,56") == 123456 and bank._amount("1,234.56") == 123456
    with pytest.raises(ValueError):
        bank.parse("x.csv", b"a;b\n1;2\n")


def test_suggestion_then_recording_is_never_doubled(session, lease):
    owner, _, tenant = lease
    credits = bank.suggest(session, owner.id, bank.parse("r.csv", CSV.encode()))
    assert credits[0].tenant_id == tenant.id and credits[0].month == "2026-03"
    assert "nom du locataire" in credits[0].reasons
    assert credits[1].tenant_id is None and credits[1].month == "2026-04"  # end of month: next rent
    item = {"fingerprint": credits[0].fingerprint, "booked_on": credits[0].booked_on, "amount_cents": 56000,
            "label": credits[0].label, "tenant_id": tenant.id, "month": "2026-03"}
    assert bank.record(session, owner.id, [item]) == (1, [])
    assert bank.record(session, owner.id, [item]) == (0, [])
    payment = session.exec(select(RentPayment)).one()
    assert payment.received_cents == 56000 and payment.is_paid
    again = bank.suggest(session, owner.id, bank.parse("r.csv", CSV.encode()))
    assert again[0].recorded and not again[1].recorded


def test_bank_pages(client_for, session, lease):
    owner, _, tenant = lease
    client = client_for(owner)
    assert "Importer un relevé" in client.get("/finances/bank").text
    preview = client.post("/finances/bank/preview", files={"statement": ("r.csv", CSV.encode(), "text/csv")})
    assert preview.status_code == 200
    assert "Léa Petit (Studio)" in preview.text and 'name="use_1"' in preview.text
    line = preview.text.split('name="line_1" value=\'')[1].split("'>")[0].replace("&#34;", '"').replace("&quot;", '"')
    recorded = client.post("/finances/bank/record", data={
        "use_1": "1", "line_1": line, "tenant_1": str(tenant.id), "month_1": "2026-03",
    })
    assert "1 paiement enregistré" in recorded.text
    assert len(session.exec(select(BankTransaction)).all()) == 1


def test_transfer_at_signing_goes_to_the_first_month(session):
    owner = create_user(session, "Claire")
    values = parse_property_form({"kind": "apartment", "name": "T2", "address": "Toulouse"}, owner, session)
    home = create_property(session, owner.id, values)
    tenant = save_tenant(session, home.id, {
        "name": "Hugo Roux", "rent_cents": 62000, "charges_cents": 3100, "deposit_cents": 62000,
        "lease_start": date(2026, 6, 16), "rent_due_day": 5,
    })
    # 15 days of 30: 31 000 + 1 550, plus the deposit, transferred on the signing day.
    credit = bank.Credit(booked_on=date(2026, 6, 16), amount_cents=31000 + 1550 + 62000, label="VIR SEPA")
    [found] = bank.suggest(session, owner.id, [credit])
    assert found.tenant_id == tenant.id and found.month == "2026-06"
    assert "premier loyer et dépôt de garantie" in found.reasons
