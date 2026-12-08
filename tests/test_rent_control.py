from datetime import date

import pytest

from app.services import lease_doc, rent_control
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _form(**extra):
    return {"kind": "apartment", "name": "Studio", "address": "4 rue Oberkampf, Paris", "surface_m2": "25", **extra}


def test_parse_reference_rents(session):
    owner = create_user(session, "Claire")
    values = parse_property_form(_form(rent_reference="25,30", rent_reference_max="30,36"), owner, session)
    assert (values["rent_reference_cents"], values["rent_reference_max_cents"]) == (2530, 3036)
    assert parse_property_form(_form(), owner, session)["rent_reference_max_cents"] is None
    with pytest.raises(ValueError):
        parse_property_form(_form(rent_reference="30", rent_reference_max="25"), owner, session)
    with pytest.raises(ValueError):
        parse_property_form(_form(rent_reference_max="900"), owner, session)


def test_cap_alert_and_lease(client_for, session):
    owner = create_user(session, "Claire")
    property_ = create_property(session, owner.id, parse_property_form(
        _form(rent_reference="25,30", rent_reference_max="30,36"), owner, session))
    tenant = save_tenant(session, property_.id, {
        "name": "Léa", "rent_cents": 80000, "charges_cents": 5000, "deposit_cents": 80000,
        "lease_start": date(2026, 1, 1),
    })
    assert rent_control.cap_cents(property_) == 75900
    assert rent_control.excess_cents(property_, tenant) == 4100
    page = client_for(owner).get(f"/properties/{property_.id}").text
    assert "dépasse de 41,00" in page and "759,00" in page

    pdf = lease_doc.lease_pdf(owner, property_, tenant, lease_doc.parse_form({}, property_, tenant))
    assert b"30,36" in pdf and b"zone d'encadrement" in pdf

    tenant.rent_cents = 75000
    assert rent_control.excess_cents(property_, tenant) == 0
