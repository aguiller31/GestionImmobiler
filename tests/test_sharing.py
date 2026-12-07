import pytest

from app.models import MemberRole
from app.services import sharing
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


@pytest.fixture
def shared(session):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    values = parse_property_form({"kind": "apartment", "name": "T2", "address": "T2, Toulouse"}, alice, session)
    property_ = create_property(session, alice.id, values)
    return alice, bob, property_


def test_owner_shares_and_changes_roles(client_for, shared, session):
    alice, bob, property_ = shared
    client = client_for(alice)
    page = client.get(f"/properties/{property_.id}/sharing")
    assert page.status_code == 200
    assert "Ajouter une personne" in page.text
    response = client.post(
        f"/properties/{property_.id}/sharing", data={"user_id": bob.id, "role": "viewer"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert sharing.member_role(session, property_.id, bob.id) == MemberRole.VIEWER
    client.post(f"/properties/{property_.id}/sharing", data={"user_id": bob.id, "role": "manager"})
    assert sharing.member_role(session, property_.id, bob.id) == MemberRole.MANAGER
    client.post(f"/properties/{property_.id}/sharing/{bob.id}/remove")
    assert sharing.member_role(session, property_.id, bob.id) is None


def test_last_owner_cannot_leave_or_be_demoted(client_for, shared, session):
    alice, _, property_ = shared
    client = client_for(alice)
    demote = client.post(f"/properties/{property_.id}/sharing", data={"user_id": alice.id, "role": "viewer"})
    assert demote.status_code == 400
    assert "au moins un propriétaire" in demote.text
    leave = client.post(f"/properties/{property_.id}/sharing/{alice.id}/remove")
    assert leave.status_code == 400
    assert sharing.member_role(session, property_.id, alice.id) == MemberRole.OWNER


def test_viewer_reads_but_cannot_change_anything(client_for, shared, session):
    alice, bob, property_ = shared
    sharing.set_member(session, property_, bob.id, MemberRole.VIEWER)
    client = client_for(bob)
    page = client.get(f"/properties/{property_.id}")
    assert page.status_code == 200
    assert "Lecture seule" in page.text
    edit = client.post(f"/properties/{property_.id}/edit", data={"name": "Renamed", "kind": "apartment"})
    assert edit.status_code == 403
    assert "lecture seule" in edit.text
    tenant = client.post(f"/properties/{property_.id}/tenants", data={"name": "X"})
    assert tenant.status_code == 403
    agenda = client.post("/agenda/tasks", data={"property_id": property_.id, "title": "Test"})
    assert agenda.status_code in (400, 403)
    share = client.post(f"/properties/{property_.id}/sharing", data={"user_id": bob.id, "role": "owner"})
    assert share.status_code == 403
    session.refresh(property_)
    assert property_.name == "T2"
    sharing_page = client.get(f"/properties/{property_.id}/sharing")
    assert "Ajouter une personne" not in sharing_page.text
    assert "lecture seule" in sharing_page.text


def test_manager_edits_but_cannot_share(client_for, shared, session):
    alice, bob, property_ = shared
    sharing.set_member(session, property_, bob.id, MemberRole.MANAGER)
    client = client_for(bob)
    edit = client.post(
        f"/properties/{property_.id}/edit",
        data={"name": "T2 rénové", "kind": "apartment", "address": "T2, Toulouse"},
        follow_redirects=False,
    )
    assert edit.status_code in (200, 303)
    session.refresh(property_)
    assert property_.name == "T2 rénové"
    share = client.post(f"/properties/{property_.id}/sharing", data={"user_id": bob.id, "role": "owner"})
    assert share.status_code == 403
