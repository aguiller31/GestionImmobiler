import hashlib
import hmac
import json
from datetime import date

from fastapi.testclient import TestClient

from app.models import ActivityLog, ApiToken
from app.services import api as api_svc
from app.services.activity import log_activity
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


def _setup(session):
    owner = create_user(session, "Claire")
    other = create_user(session, "Marc")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    save_tenant(session, home.id, {"name": "Léa", "rent_cents": 60000, "charges_cents": 0, "deposit_cents": 0,
                                   "lease_start": date(2026, 1, 1)})
    return owner, other, home


def test_api_needs_a_key_and_reads_only_own_data(client_for, session):
    owner, other, home = _setup(session)
    client_for(owner)  # installs the session override
    from app.main import app

    client = TestClient(app)
    assert client.get("/api/v1/properties").status_code == 401
    assert client.get("/api/v1/properties", headers={"Authorization": "Bearer imm_nope"}).status_code == 401
    token = api_svc.create_token(session, owner, "Script")
    assert session.exec(select(ApiToken)).one().token_hash != token
    auth = {"Authorization": f"Bearer {token}"}
    data = client.get("/api/v1/properties", headers=auth).json()
    assert [p["name"] for p in data["properties"]] == ["T2"]
    assert client.get(f"/api/v1/properties/{home.id}/tenants", headers=auth).json()["tenants"][0]["rent_cents"] == 60000
    assert "items" in client.get("/api/v1/agenda", headers=auth).json()
    assert client.get("/api/v1/finances/2026", headers=auth).json()["unit"] == "cents"
    assert client.post("/api/v1/properties", headers=auth).status_code == 405
    stranger = {"Authorization": f"Bearer {api_svc.create_token(session, other, 'x')}"}
    assert client.get(f"/api/v1/properties/{home.id}/tenants", headers=stranger).status_code == 404


def test_webhooks_are_signed_and_sent_for_members(session, monkeypatch):
    owner, other, home = _setup(session)
    hook = api_svc.add_webhook(session, owner, "https://exemple.fr/hook")
    api_svc.add_webhook(session, other, "https://autre.fr/hook")  # not a member of home
    sent = []
    monkeypatch.setattr(api_svc, "_post", lambda url, body, headers: sent.append((url, body, headers)) or "HTTP 200")
    monkeypatch.setattr(api_svc.threading, "Thread",
                        lambda target, args, **kw: type("T", (), {"start": lambda self: target(*args)})())
    log_activity(session, home.id, owner.id, "rent", "Loyer de mars coché")
    assert [url for url, _, _ in sent] == ["https://exemple.fr/hook"]
    _, body, headers = sent[0]
    assert json.loads(body)["label"] == "Loyer de mars coché" and headers["X-Immobilier-Event"] == "rent"
    expected = "sha256=" + hmac.new(hook.secret.encode(), body, hashlib.sha256).hexdigest()
    assert headers["X-Immobilier-Signature"] == expected
    assert len(session.exec(select(ActivityLog)).all()) == 1
    from sqlmodel import Session

    from app.models import Webhook

    with Session(session.get_bind()) as fresh:
        assert fresh.get(Webhook, hook.id).last_status.endswith("HTTP 200")


def test_settings_page(client_for, session):
    owner, _, _ = _setup(session)
    client = client_for(owner)
    page = client.post("/settings/api/tokens", data={"label": "Home Assistant"})
    assert "imm_" in page.text and "Home Assistant" in page.text
    assert client.post("/settings/api/webhooks", data={"url": "ftp://x"}).status_code == 400
    client.post("/settings/api/webhooks", data={"url": "https://exemple.fr/h"})
    assert "https://exemple.fr/h" in client.get("/settings/api").text
