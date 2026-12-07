from dataclasses import replace

import pytest

from app.routes import web
from app.services.users import create_user, is_admin


@pytest.fixture
def admin_named(monkeypatch):
    def set_name(name):
        monkeypatch.setattr(web, "settings", replace(web.settings, admin_username=name))
        from app import config
        monkeypatch.setattr(config, "settings", replace(config.settings, admin_username=name))
    return set_name


def test_is_admin_rules(session):
    antoine = create_user(session, "Antoine")
    marie = create_user(session, "Marie")
    assert is_admin(session, marie, "")  # not configured: everyone
    assert is_admin(session, marie, "paul")  # nobody has that name yet: everyone
    assert is_admin(session, antoine, "antoine") and not is_admin(session, marie, "ANTOINE")


def test_only_admin_manages_users(client_for, session, admin_named):
    antoine = create_user(session, "Antoine")
    marie = create_user(session, "Marie")
    admin_named("antoine")
    other = client_for(marie)
    assert other.get("/users").status_code == 403
    assert other.post("/users", data={"name": "Paul"}).status_code == 403
    assert other.post(f"/users/{antoine.id}/rename", data={"name": "X"}).status_code == 403
    assert other.post(f"/users/{antoine.id}/delete").status_code == 403
    assert 'href="/users"' not in other.get("/").text
    admin = client_for(antoine)
    assert admin.get("/users").status_code == 200
    assert 'href="/users"' in admin.get("/").text
    response = admin.post(f"/users/{marie.id}/rename", data={"name": "Marie D."}, follow_redirects=False)
    assert response.status_code == 303
