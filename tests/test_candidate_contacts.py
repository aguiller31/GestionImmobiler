"""Each rental candidate gets a temporary contact, so that their e-mails and calls show up in
« Échanges » (fictitious people)."""

from datetime import date, timedelta

from sqlmodel import select

from app.models import Candidate, Contact, LeaseGuarantee, ContactEmail, ContactProperty, ContactRole, Interaction
from app.services import candidate_contacts, candidates
from app.services.contacts import create_contact
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from app.timeutil import utcnow


def _setup(session):
    owner = create_user(session, "claire")
    form = {"kind": "apartment", "name": "Studio Capitole", "address": "12 rue du Capitole, 31000 Toulouse"}
    return owner, create_property(session, owner.id, parse_property_form(form, owner, session))


def _roles(session, contact_id):
    return [row.role for row in session.exec(select(ContactProperty).where(ContactProperty.contact_id == contact_id)).all()]


def test_candidate_contact_follows_the_candidate_and_goes_with_them(session):
    owner, home = _setup(session)
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org", "phone": "06 11 22 33 44"},
                         owner.id)
    contact = session.get(Contact, lea.contact_id)
    assert contact.temporary and contact.user_id == owner.id and contact.display_name == "Léa Petit"
    assert session.exec(select(ContactEmail.email).where(ContactEmail.contact_id == contact.id)).all() == ["lea@example.org"]
    assert _roles(session, contact.id) == [ContactRole.CANDIDATE]  # mail synchronisation picks it up
    candidates.update(session, lea, {"name": "Léa Petit-Roux", "email": "lea.pr@example.org", "status": "visit"}, owner.id)
    assert contact.display_name == "Léa Petit-Roux" and contact.email == "lea.pr@example.org"
    # Refused, then deleted three months later: the contact and its exchanges go too.
    session.add(Interaction(contact_id=contact.id, kind="note", occurred_at=utcnow(), summary="Appel"))
    candidates.set_status(session, lea, "refused")
    lea.updated_at = utcnow() - timedelta(days=candidates.RETENTION_DAYS + 1)
    session.add(lea)
    session.commit()
    contact_id = contact.id
    assert candidates.purge_closed(session, home.id) == 1
    session.expire_all()
    assert session.get(Contact, contact_id) is None
    assert session.exec(select(Interaction).where(Interaction.contact_id == contact_id)).all() == []


def test_existing_contact_is_reused_and_kept(session):
    owner, home = _setup(session)
    known = create_contact(session, "person", "Tom Roux", owner.id, email="TOM@example.org")
    tom = candidates.add(session, home.id, {"name": "Tom", "email": "tom@example.org"}, owner.id)
    assert tom.contact_id == known.id and not known.temporary and known.display_name == "Tom Roux"
    candidates.delete(session, tom)
    session.expire_all()
    assert session.get(Contact, known.id) is not None and _roles(session, known.id) == []


def test_retained_candidate_keeps_their_contact_as_tenant(session):
    owner, home = _setup(session)
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org"}, owner.id)
    contact_id = lea.contact_id
    tenant = candidates.retain(session, home, lea, {"lease_start": date(2026, 4, 1).isoformat(), "rent": "520"}, owner.id)
    contact = session.get(Contact, contact_id)
    assert tenant.contact_id == contact_id and not contact.temporary
    assert _roles(session, contact_id) == [ContactRole.TENANT]


def test_older_candidates_get_a_contact_and_orphans_are_removed(session):
    owner, home = _setup(session)
    old = Candidate(property_id=home.id, name="Ancien Candidat", email="ancien@example.org")
    session.add(old)
    session.commit()
    candidate_contacts.sync_missing(session, home.id, owner.id)
    assert old.contact_id is not None
    orphan = Contact(kind="person", display_name="Sans candidat", user_id=owner.id, temporary=True)
    session.add(orphan)
    session.commit()
    assert candidate_contacts.purge_orphans(session, owner.id) == 1
    assert session.get(Contact, old.contact_id) is not None


def test_retained_candidate_guarantors_become_contacts(session):
    owner, home = _setup(session)
    known = create_contact(session, "person", "Paul Petit", owner.id, email="paul@example.org")
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org"}, owner.id)
    candidates.add_guarantor(session, lea, {"name": "Anne Petit", "relation": "mère", "email": "anne@example.org",
                                            "phone": "06 55 44 33 22"})
    candidates.add_guarantor(session, lea, {"name": "Paul", "email": "PAUL@example.org"})
    tenant = candidates.retain(session, home, lea, {"lease_start": date(2026, 4, 1).isoformat(), "rent": "520"}, owner.id)
    rows = session.exec(select(LeaseGuarantee).where(LeaseGuarantee.tenant_id == tenant.id)
                        .order_by(LeaseGuarantee.id)).all()
    anne = session.get(Contact, rows[0].contact_id)
    assert anne.display_name == "Anne Petit" and not anne.temporary and anne.user_id == owner.id
    assert anne.email == "anne@example.org" and "Léa Petit (mère)" in anne.notes
    assert _roles(session, anne.id) == [ContactRole.GUARANTOR]
    assert rows[1].contact_id == known.id and _roles(session, known.id) == [ContactRole.GUARANTOR]
    assert session.exec(select(ContactProperty.start_date).where(
        ContactProperty.contact_id == anne.id)).one() == date(2026, 4, 1)


def test_guarantor_role_ends_with_the_lease(session):
    from app.services import contact_roles, deposit
    from app.services.tenancy import save_tenant

    owner, home = _setup(session)
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org"}, owner.id)
    candidates.add_guarantor(session, lea, {"name": "Anne Petit", "email": "anne@example.org"})
    tenant = candidates.retain(session, home, lea, {"lease_start": date(2025, 4, 1).isoformat(), "rent": "520"}, owner.id)
    anne_id = session.exec(select(LeaseGuarantee.contact_id).where(LeaseGuarantee.tenant_id == tenant.id)).one()

    def role():
        session.expire_all()
        return session.exec(select(ContactProperty).where(ContactProperty.contact_id == anne_id,
                                                          ContactProperty.role == ContactRole.GUARANTOR)).one()

    assert role().end_date is None and not contact_roles.is_former(role())
    save_tenant(session, home.id, {"lease_end": date(2026, 3, 31)}, tenant)
    assert role().end_date == date(2026, 3, 31) and contact_roles.is_former(role(), date(2026, 4, 1))
    assert not contact_roles.is_former(role(), date(2026, 3, 1))  # still guarantor until the end
    save_tenant(session, home.id, {"lease_end": None}, tenant)  # end date removed: guarantor again
    assert role().end_date is None
    # The keys returned end the lease too (deposit page).
    deposit.save(session, tenant, {"deductions": [], "conform": True, "keys_returned": date(2026, 5, 2),
                                   "returned_on": None})
    assert role().end_date == date(2026, 5, 2)
