from datetime import date

from sqlmodel import select

from app.models import Entity, Expense, ExpenseCategory
from app.services import rent as rent_svc
from app.services import rent_mail
from app.services.entities import filter_properties, parse_form
from app.services.identity import display_name, landlord_lines
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _setup(session):
    owner = create_user(session, "claire")
    owner.first_name, owner.last_name, owner.phone = "Claire", "Martin", "06 12 34 56 78"
    session.add(owner)
    flat = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "12 rue du Capitole, Toulouse"}, owner, session))
    house = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Maison", "address": "3 rue des Lilas, Albi"}, owner, session))
    return owner, flat, house


def test_parse_form_validates():
    values = parse_form({"name": "SCI Les Tilleuls", "kind": "sci_ir", "siren": "123 456 789", "address": "1 place X\n31000 Toulouse"})
    assert values == {"name": "SCI Les Tilleuls", "kind": "sci_ir", "siren": "123456789", "address": "1 place X\n31000 Toulouse"}
    for bad in ({"name": ""}, {"name": "X", "kind": "sarl"}, {"name": "X", "siren": "12"}):
        try:
            parse_form(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_entity_is_landlord_on_documents(session):
    owner, flat, _ = _setup(session)
    entity = Entity(user_id=owner.id, name="SCI Les Tilleuls", kind="sci_ir", siren="123456789", address="1 place X\n31000 Toulouse")
    session.add(entity)
    session.commit()
    assert display_name(owner, flat) == "Claire Martin"
    flat.entity_id = entity.id
    session.add(flat)
    session.commit()
    assert display_name(owner, flat) == "SCI Les Tilleuls, représentée par Claire Martin"
    assert landlord_lines(owner, flat) == ["1 place X", "31000 Toulouse", "SIREN 123456789", "Tél. 06 12 34 56 78"]

    tenant = save_tenant(session, flat.id, {
        "name": "Léa Petit", "email": "lea@exemple.fr", "rent_cents": 52000, "charges_cents": 4000,
        "deposit_cents": 52000, "lease_start": date(2026, 1, 1), "rent_due_day": 5,
        "rent_tracking_since": date(2026, 1, 1),
    })
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    pdf = rent_mail.receipt_pdf(rent_mail.receipt_data(session, flat, tenant, "2026-03", owner))
    for text in ("SCI Les Tilleuls, représentée par Claire Martin", "SIREN 123456789"):
        assert text.encode("cp1252") in pdf


def test_pages_select_and_finance_filter(client_for, session):
    owner, flat, house = _setup(session)
    client = client_for(owner)
    assert "Aucune structure" in client.get("/entities").text
    response = client.post("/entities", data={"name": "SCI Les Tilleuls", "kind": "sci_is", "siren": "123456789"},
                           follow_redirects=False)
    assert response.status_code == 303
    entity = session.exec(select(Entity)).one()
    assert client.post("/entities", data={"name": ""}).status_code == 400

    form = client.get(f"/properties/{flat.id}/edit?partial=true").text
    assert 'name="entity_id"' in form and "SCI Les Tilleuls" in form
    values = {"kind": "apartment", "name": "T2", "address": "12 rue du Capitole, Toulouse", "entity_id": str(entity.id)}
    assert client.post(f"/properties/{flat.id}/edit", data=values, follow_redirects=False).status_code in (200, 303)
    session.refresh(flat)
    assert flat.entity_id == entity.id
    assert "Détenu par" in client.get(f"/properties/{flat.id}").text

    # An edit without the field keeps the owner; an unknown entity is refused.
    assert parse_property_form({"kind": "apartment", "name": "T2", "address": "x"}, owner, session).get("entity_id", "kept") == "kept"
    try:
        parse_property_form({"kind": "apartment", "name": "T2", "address": "x", "entity_id": "999"}, owner, session)
        raise AssertionError("unknown entity accepted")
    except ValueError:
        pass

    assert [p.name for p in filter_properties([flat, house], str(entity.id))] == ["T2"]
    assert [p.name for p in filter_properties([flat, house], "perso")] == ["Maison"]
    for prop, amount in ((flat, 10000), (house, 20000)):
        session.add(Expense(property_id=prop.id, spent_on=date(2026, 3, 1), label="Travaux", amount_cents=amount,
                            category=ExpenseCategory.WORKS))
    session.commit()
    page = client.get(f"/finances?year=2026&entity={entity.id}").text.split('id="main-content"', 1)[1]
    assert "SCI Les Tilleuls" in page and "Maison" not in page
    assert "Maison" in client.get("/finances?year=2026&entity=perso").text
    assert "impôt sur les sociétés" in client.get(f"/finances/tax?year=2026&entity={entity.id}").text
    fec = client.get(f"/finances/fec?year=2026&entity={entity.id}").text
    assert "100,00" in fec and "200,00" not in fec

    assert client.post(f"/entities/{entity.id}/delete", follow_redirects=False).status_code == 303
    session.refresh(flat)
    assert flat.entity_id is None
