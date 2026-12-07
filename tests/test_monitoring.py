import json
from collections import namedtuple
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.models import MailAccount
from app.services import monitoring
from app.services.users import create_user

Usage = namedtuple("Usage", "total used free")


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(data_dir=tmp_path, backup_dir=tmp_path / "b", backup_hour=3,
                           mail_timeout_sec=5, push_contact="mailto:x@example.com")


def _by_key(results):
    return {item["key"]: item for item in results}


def test_checks_report_disk_backup_and_mail(session, config, monkeypatch):
    monkeypatch.setattr(monitoring.shutil, "disk_usage", lambda path: Usage(100 * 1024**3, 0, 50 * 1024**3))
    results = _by_key(monitoring.checks(session, config))
    assert results["disk"]["ok"] is True
    assert results["backup"]["ok"] is False  # never succeeded
    assert results["mail"]["ok"] is None
    (config.data_dir / "backup-status.json").write_text(json.dumps(
        {"last_success": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
    monkeypatch.setattr(monitoring.shutil, "disk_usage", lambda path: Usage(100 * 1024**3, 0, 512 * 1024**2))
    user = create_user(session, "Alice")
    session.add(MailAccount(user_id=user.id, label="Perso", username="a@gmail.com", last_error="Mot de passe refusé"))
    session.commit()
    results = _by_key(monitoring.checks(session, config))
    assert results["backup"]["ok"] is True
    assert results["disk"]["ok"] is False
    assert results["mail"]["ok"] is False and "Perso" in results["mail"]["detail"]
    assert monitoring.summary(list(results.values())) == "problem"


def test_alerts_only_when_a_check_changes(session, config, monkeypatch):
    sent = []
    monkeypatch.setattr(monitoring, "alert", lambda session, config, title, body, *a: sent.append((title, body)))
    monkeypatch.setattr(monitoring.shutil, "disk_usage", lambda path: Usage(100 * 1024**3, 0, 50 * 1024**3))
    monitoring.run(session, config)
    monitoring.run(session, config)
    assert len(sent) == 1 and "Sauvegardes" in sent[0][1]
    config.backup_dir = None
    monitoring.run(session, config)
    assert sent[-1][0] == "Problème résolu"


def test_status_page_and_health_show_checks(client_for, session):
    user = create_user(session, "Alice")
    client = client_for(user)
    assert "Surveillance" in client.get("/status").text
    data = client.get("/health").json()
    assert data["status"] in ("ok", "problem")
    assert {item["key"] for item in data["checks"]} >= {"disk", "backup", "mail", "calendar"}
