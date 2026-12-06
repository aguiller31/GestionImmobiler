from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app.db import get_session
from app.models import EventKind, KeyInfo, Tenant
from app.routes import web
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import (
    current_tenant,
    is_tenant_current,
    list_tenants,
    parse_event_form,
    parse_tenant_form,
)
from app.services.users import create_user


def _tenant(start: date, end: date | None = None, tenant_id: int = 1) -> Tenant:
    return Tenant(
        id=tenant_id,
        property_id=1,
        name="Locataire",
        rent_cents=85000,
        charges_cents=10000,
        deposit_cents=85000,
        lease_start=start,
        lease_end=end,
    )


def test_rented_status_includes_start_and_end_dates():
    today = date(2026, 12, 2)

    assert is_tenant_current(_tenant(today), today)
    assert is_tenant_current(_tenant(date(2026, 1, 1), today), today)
    assert not is_tenant_current(_tenant(date(2026, 12, 3)), today)
    assert not is_tenant_current(_tenant(date(2025, 1, 1), date(2026, 12, 1)), today)


def test_current_tenant_selects_latest_active_lease_and_vacancy_returns_none():
    today = date(2026, 12, 2)
    older = _tenant(date(2025, 1, 1), tenant_id=1)
    newer = _tenant(date(2026, 1, 1), tenant_id=2)
    future = _tenant(date(2027, 1, 1), tenant_id=3)

    assert current_tenant([older, newer, future], today) is newer
    assert current_tenant([future], today) is None


def test_tenant_and_event_forms_validate_money_dates_and_event_kind():
    tenant_values = parse_tenant_form(
        {
            "name": "  Ada  ",
            "phone": "",
            "email": "ada@example.test",
            "rent": "925,50",
            "charges": "75",
            "deposit": "925.50",
            "lease_start": "2026-01-01",
            "lease_end": "",
            "notice_date": "",
            "notes": "",
        }
    )
    assert tenant_values["name"] == "Ada"
    assert tenant_values["rent_cents"] == 92550
    assert tenant_values["charges_cents"] == 7500

    event_values = parse_event_form(
        {
            "kind": EventKind.ASSEMBLY.value,
            "date": "2026-12-02",
            "title": "Assemblée générale",
            "description": "",
        }
    )
    assert event_values["kind"] == EventKind.ASSEMBLY
    with pytest.raises(ValueError, match="loyer"):
        parse_tenant_form(
            {
                "name": "Ada",
                "rent": "",
                "charges": "0",
                "deposit": "0",
                "lease_start": "2026-01-01",
            }
        )


def test_property_page_and_emergency_sheet_render_with_tenant_and_key_info(session):
    user = create_user(session, "Alice")
    values = parse_property_form(
        {"kind": "apartment", "name": "Appartement", "address": "1 rue de Paris"},
        user,
        session,
    )
    property_ = create_property(session, user.id, values)
    session.add(
        Tenant(
            property_id=property_.id,
            name="Ada",
            rent_cents=90000,
            charges_cents=10000,
            deposit_cents=90000,
            lease_start=date.today(),
        )
    )
    session.add(KeyInfo(property_id=property_.id, label="Syndic", value="Immo"))
    session.commit()

    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.mount(
        "/static",
        StaticFiles(directory=str(web.APP_DIR / "static")),
        name="static",
    )

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    with TestClient(test_app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}")
        assert page.status_code == 200
        assert "Loué" in page.text
        assert "Ada" in page.text
        assert "Journal des événements" in page.text
        dashboard = client.get("/")
        assert "900,00 €" in dashboard.text
        assert "Loué" in dashboard.text

        edit_fragment = client.get(
            f"/properties/{property_.id}/edit?partial=true",
            headers={"HX-Request": "true"},
        )
        assert edit_fragment.status_code == 200
        assert 'id="property-info"' in edit_fragment.text
        updated = client.post(
            f"/properties/{property_.id}/edit",
            headers={"HX-Request": "true"},
            data={
                "kind": "apartment",
                "name": "Appartement rénové",
                "address": "2 rue de Paris",
                "lot": "",
                "surface_m2": "",
                "floor": "",
                "purchase_price": "",
                "purchase_date": "",
                "notes": "",
                "parent_id": "",
                "archived": "",
            },
        )
        assert updated.status_code == 200
        assert "Appartement rénové" in updated.text

        tenant_response = client.post(
            f"/properties/{property_.id}/tenants",
            headers={"HX-Request": "true"},
            data={
                "name": "Sam",
                "phone": "",
                "email": "",
                "rent": "950",
                "charges": "80",
                "deposit": "950",
                "lease_start": date.today().isoformat(),
                "lease_end": "",
                "notice_date": "",
                "notes": "",
            },
        )
        assert tenant_response.status_code == 200
        assert "Sam" in tenant_response.text
        assert 'id="rental-summary"' in tenant_response.text
        assert 'hx-swap-oob="outerHTML"' in tenant_response.text
        assert len(list_tenants(session, property_.id)) == 2

        event_response = client.post(
            f"/properties/{property_.id}/events",
            headers={"HX-Request": "true"},
            data={
                "kind": "works",
                "date": date.today().isoformat(),
                "title": "Réfection peinture",
                "description": "Séjour",
            },
        )
        assert event_response.status_code == 200
        assert "Réfection peinture" in event_response.text
        assert "HX-Refresh" not in event_response.headers

        emergency = client.get(f"/properties/{property_.id}/emergency")
        assert emergency.status_code == 200
        assert "Immo" in emergency.text
        assert "window.print()" in emergency.text
