from datetime import date, datetime, timedelta

import pytest

from app.models import Candidate
from app.services import candidates
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def home(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    save_tenant(session, property_.id, {"name": "Ancien", "rent_cents": 50000, "charges_cents": 5000,
                                         "deposit_cents": 50000, "lease_start": date(2024, 1, 1)})
    return owner, property_


def test_add_validates_and_computes_ratio(session, home):
    _, property_ = home
    with pytest.raises(ValueError):
        candidates.add(session, property_.id, {"name": ""})
    with pytest.raises(ValueError):
        candidates.add(session, property_.id, {"name": "A", "dossier_url": "http://x"})
    row = candidates.add(session, property_.id, {"name": "Léa", "income": "2 200", "doc_identity": "on", "doc_tax": "on"})
    assert row.income_cents == 220000 and candidates.checked(row) == ["identity", "tax"]
    assert candidates.effort_ratio(row, 55000) == 4.0


def test_closed_candidates_are_purged_after_three_months(session, home):
    _, property_ = home
    old = Candidate(property_id=property_.id, name="Old", status="refused",
                    updated_at=datetime.utcnow() - timedelta(days=100))
    kept = Candidate(property_id=property_.id, name="Kept", status="visit",
                     updated_at=datetime.utcnow() - timedelta(days=100))
    session.add_all([old, kept])
    session.commit()
    assert candidates.purge_closed(session, property_.id) == 1
    assert [row.name for row in session.query(Candidate).all()] == ["Kept"]


def test_pages(client_for, session, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/candidates"
    assert "Aucun candidat" in client.get(base).text
    response = client.post(base, data={"name": "Léa Petit", "income": "1800", "status": "visit", "guarantee": "visale"},
                           follow_redirects=False)
    assert response.status_code == 303
    row = session.query(Candidate).one()
    page = client.get(base).text
    assert "Léa Petit" in page and "× 3,3" in page and "550,00" in page
    client.post(f"{base}/{row.id}", data={"status": "accepted"})
    session.refresh(row)
    assert row.status == "accepted"
    assert client.post(base, data={"name": ""}).status_code == 400
    client.post(f"{base}/{row.id}/delete")
    assert session.query(Candidate).count() == 0
