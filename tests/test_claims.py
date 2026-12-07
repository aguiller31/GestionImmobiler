from datetime import date

import pytest

from app.models import InsuranceClaim
from app.services import claims
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


def test_declaration_deadline_counts_working_days():
    friday = date(2026, 12, 4)
    assert claims.declaration_deadline(InsuranceClaim(property_id=1, kind="water", title="x", occurred_on=friday)) == date(2026, 12, 11)
    assert claims.declaration_deadline(InsuranceClaim(property_id=1, kind="theft", title="x", occurred_on=friday)) == date(2026, 12, 8)
    assert claims.declaration_deadline(InsuranceClaim(property_id=1, kind="natural", title="x", occurred_on=friday)) is None


def test_parse_form():
    with pytest.raises(ValueError):
        claims.parse_form({"kind": "water", "title": "Fuite"})
    values = claims.parse_form({"kind": "water", "title": "Fuite", "occurred_on": "2026-12-01", "declared_on": "2026-12-02"})
    assert values["status"] == "declared"


def test_claim_lifecycle(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    client = client_for(owner)
    base = f"/properties/{home.id}/claims"
    assert base in client.get(f"/properties/{home.id}").text
    response = client.post(base, data={"kind": "water", "title": "Fuite sous l’évier",
                                       "occurred_on": date.today().isoformat(), "claimed": "1200"}, follow_redirects=False)
    assert response.status_code == 303
    claim = session.exec(select(InsuranceClaim)).one()
    assert claim.status == "open" and claim.claimed_cents == 120000
    assert "À déclarer" in client.get(base).text
    client.post(f"{base}/{claim.id}", data={"status": "paid", "declared_on": date.today().isoformat(),
                                            "reference": "S-42", "paid": "950,50"})
    session.refresh(claim)
    assert (claim.status, claim.reference, claim.paid_cents) == ("paid", "S-42", 95050)
    assert client.post(f"{base}/{claim.id}", data={"status": "nope"}).status_code == 400
    client.post(f"{base}/{claim.id}/delete")
    assert len(session.exec(select(InsuranceClaim)).all()) == 0
