"""Updating the application from the interface: git steps on a throwaway repository and its
« origin », and the page's access rules."""

import subprocess
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.services import auth, updates
from app.services.users import create_user

IDENTITY = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "init.defaultBranch=main"]


def run(cwd, *args):
    return subprocess.run(["git", *IDENTITY, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text, message):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")
    run(repo, "add", name)
    run(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repos(tmp_path):
    """``server``: the checkout the service runs from; ``dev``: where new versions are pushed."""
    origin = tmp_path / "origin.git"
    run(tmp_path, "init", "-q", "--bare", str(origin))
    dev = tmp_path / "dev"
    run(tmp_path, "clone", "-q", str(origin), str(dev))
    commit(dev, "README.md", "v1\n", "First version")
    run(dev, "push", "-q", "origin", "HEAD:main")
    server = tmp_path / "server"
    run(tmp_path, "clone", "-q", "--branch", "main", str(origin), str(server))
    return SimpleNamespace(origin=origin, dev=dev, server=server, config=SimpleNamespace(data_dir=tmp_path, backup_dir=None))


def test_fetch_and_compare_list_the_new_commits_and_risky_files(repos):
    commit(repos.dev, "requirements.txt", "fastapi\n", "Add a dependency")
    commit(repos.dev, "app/db.py", "# migration 34\n", "Add migration 34")
    run(repos.dev, "push", "-q", "origin", "HEAD:main")
    assert updates.compare("main", repos.server).ahead == 0  # not fetched yet
    updates.fetch(repos.server)
    state = updates.status(repos.server)
    assert state.branch == "main" and state.branches == ["main"] and state.fetched_at is not None
    result = updates.compare("main", repos.server)
    assert (result.ahead, result.behind, result.is_current) == (2, 0, True)
    assert [c.subject for c in result.commits] == ["Add migration 34", "Add a dependency"]
    assert any("dépendances" in text for text in result.warnings) and any("migrations" in text for text in result.warnings)
    with pytest.raises(updates.UpdateError, match="n’existe pas"):
        updates.compare("main; rm -rf /", repos.server)


def test_apply_fast_forwards_switches_branch_and_goes_back(repos, monkeypatch):
    installed = []
    monkeypatch.setattr(updates, "_pip", lambda root: installed.append(root))
    first = run(repos.server, "rev-parse", "HEAD")
    commit(repos.dev, "requirements.txt", "fastapi\n", "Add a dependency")
    run(repos.dev, "push", "-q", "origin", "HEAD:main")
    run(repos.dev, "checkout", "-q", "-b", "next")
    commit(repos.dev, "NEXT.md", "next\n", "Try something")
    run(repos.dev, "push", "-q", "origin", "next")
    updates.fetch(repos.server)
    lines = []

    assert updates.apply(repos.config, "main", checkout=False, pull=True, log=lines.append, root=repos.server)
    assert (repos.server / "requirements.txt").exists() and installed == [repos.server]
    assert updates.previous(repos.config)["commit"] == first
    assert not updates.apply(repos.config, "main", checkout=False, pull=True, log=lines.append, root=repos.server)
    assert "Déjà à jour" in lines[-1]

    assert updates.apply(repos.config, "next", checkout=True, pull=True, log=lines.append, root=repos.server)
    assert updates.status(repos.server).branch == "next" and (repos.server / "NEXT.md").exists()
    assert updates.previous(repos.config)["branch"] == "main"

    assert updates.rollback(repos.config, lines.append, root=repos.server)
    assert updates.status(repos.server).branch == "main" and not (repos.server / "NEXT.md").exists()
    assert updates.previous(repos.config) is None


def test_apply_never_overwrites_local_work(repos):
    commit(repos.dev, "README.md", "v2\n", "Second version")
    run(repos.dev, "push", "-q", "origin", "HEAD:main")
    updates.fetch(repos.server)
    log = [].append
    (repos.server / "README.md").write_text("edited on the server\n", encoding="utf-8")
    assert updates.status(repos.server).dirty == ["README.md"]
    with pytest.raises(updates.UpdateError, match="modifiés sur le serveur"):
        updates.apply(repos.config, "main", checkout=False, pull=True, log=log, root=repos.server)
    run(repos.server, "checkout", "--", "README.md")
    commit(repos.server, "LOCAL.md", "local\n", "Local commit")  # diverged from origin/main
    before = run(repos.server, "rev-parse", "HEAD")
    assert (updates.compare("main", repos.server).ahead, updates.compare("main", repos.server).behind) == (1, 1)
    with pytest.raises(updates.UpdateError, match="avance rapide"):
        updates.apply(repos.config, "main", checkout=False, pull=True, log=log, root=repos.server)
    assert run(repos.server, "rev-parse", "HEAD") == before
    with pytest.raises(updates.UpdateError, match="Passer sur cette branche"):
        updates.apply(repos.config, "main", checkout=False, pull=False, log=log, root=repos.server)


def test_restart_stops_the_server_and_exits_for_systemd(monkeypatch):
    signals, exits = [], []
    monkeypatch.setattr(updates.os, "kill", lambda pid, sig: signals.append(sig))
    monkeypatch.setattr(updates.os, "_exit", exits.append)
    monkeypatch.setattr(updates, "_restart_requested", False)
    updates.exit_if_restarting()
    assert exits == []
    monkeypatch.setenv("INVOCATION_ID", "abc")
    job = updates.start("update", lambda log: True, restart=True)
    for _ in range(100):
        if signals:
            break
        time.sleep(0.05)
    assert job.ok and job.restarting and signals == [updates.signal.SIGTERM]
    updates.exit_if_restarting()
    assert exits == [updates.RESTART_EXIT_CODE]
    monkeypatch.delenv("INVOCATION_ID")
    job = updates.start("update", lambda log: True, restart=True)
    for _ in range(100):
        if not job.running:
            break
        time.sleep(0.05)
    assert not job.restarting and "à la main" in job.lines[-1]


PASSWORD = "correct horse battery"


def test_update_page_is_for_the_signed_in_admin_only(client_for, session, repos, monkeypatch):
    from app.routes import updates as route

    antoine, marie = create_user(session, "Antoine"), create_user(session, "Marie")
    monkeypatch.setattr(updates, "ROOT", repos.server)
    off = replace(route.settings, admin_username="antoine", self_update=False, data_dir=repos.config.data_dir)
    monkeypatch.setattr(route, "settings", off)
    assert "APP_SELF_UPDATE=1" in client_for(antoine).get("/settings/updates").text
    monkeypatch.setattr(route, "settings", replace(off, self_update=True))
    assert client_for(marie).post("/settings/updates/fetch", data={"branch": "main"}).status_code == 403
    # The cookie alone is not enough: a password session is needed.
    assert "Connectez-vous" in client_for(antoine).get("/settings/updates").text

    auth.login_limiter.reset("testclient")
    auth.set_password(session, antoine, PASSWORD, PASSWORD)
    client = client_for()
    client.post("/login", data={"user_id": antoine.id, "password": PASSWORD})
    commit(repos.dev, "README.md", "v2\n", "Second version")
    run(repos.dev, "push", "-q", "origin", "HEAD:main")
    assert client.post("/settings/updates/fetch", data={"branch": "main"}, follow_redirects=False).status_code == 303
    page = client.get("/settings/updates?branch=main").text
    assert "Second version" in page and "1 nouveauté" in page and 'action="/settings/updates/apply"' in page
    stranger = client_for()
    assert stranger.post("/settings/updates/apply", data={"branch": "main", "pull": "1"}).status_code in (401, 403)


def test_watcher_reports_each_new_commit_once_on_every_branch(repos, monkeypatch):
    config = SimpleNamespace(data_dir=repos.config.data_dir)
    run(repos.dev, "checkout", "-q", "-b", "next")
    commit(repos.dev, "OLD.md", "old\n", "Older work")
    run(repos.dev, "push", "-q", "origin", "next")
    # First check: only takes note of the branches (nothing reported at install).
    assert updates.check_news(config, repos.server) == [] and updates.news(config) == []
    # A commit on another branch than the one in service.
    commit(repos.dev, "NEW.md", "new\n", "Try the new screen")
    run(repos.dev, "push", "-q", "origin", "next")
    [item] = updates.check_news(config, repos.server)
    assert (item["branch"], item["ahead"], item["subject"]) == ("next", 2, "Try the new screen")
    assert updates.check_news(config, repos.server) == []  # never twice for the same commit
    # The banner shows it once; the update page still lists it.
    assert [row["branch"] for row in updates.take_notice(config)] == ["next"]
    assert updates.take_notice(config) == [] and len(updates.news(config)) == 1
    updates.dismiss(config)
    assert updates.news(config) == [] and updates.check_news(config, repos.server) == []
    # A new commit on main: reported again.
    run(repos.dev, "checkout", "-q", "main")
    commit(repos.dev, "README.md", "v2\n", "Second version")
    run(repos.dev, "push", "-q", "origin", "HEAD:main")
    assert [row["branch"] for row in updates.check_news(config, repos.server)] == ["main"]
    # Applied: no longer news.
    monkeypatch.setattr(updates, "_pip", lambda root: None)
    updates.apply(SimpleNamespace(data_dir=config.data_dir, backup_dir=None), "main", checkout=False, pull=True,
                  log=[].append, root=repos.server)
    updates.check_news(config, repos.server, fetch_first=False)
    assert [row["branch"] for row in updates.news(config)] == []


def test_watcher_banner_and_ignore_for_the_admin(client_for, session, database_engine, repos, monkeypatch):
    from app.routes import updates as route
    from app.routes import web

    antoine, marie = create_user(session, "Antoine"), create_user(session, "Marie")
    on = replace(route.settings, admin_username="antoine", self_update=True, data_dir=repos.config.data_dir)
    monkeypatch.setattr(route, "settings", on)
    monkeypatch.setattr(web, "settings", on)
    updates._save_watch(on, {"seen": {"next": "abc"}, "news": {"next": {
        "branch": "next", "sha": "abc1234", "ahead": 3, "subject": "New screen", "at": "2026-12-08T10:00:00",
        "shown": False}}})
    assert "Mise à jour disponible" not in client_for(marie).get("/").text
    assert client_for(marie).post("/settings/updates/dismiss").status_code == 403
    admin = client_for(antoine)
    page = admin.get("/").text
    assert "Mise à jour disponible" in page and "New screen" in page and "Mise à jour (1 nouveauté)" in page
    page = admin.get("/").text
    assert "Mise à jour disponible" not in page and "Mise à jour (1 nouveauté)" in page  # banner once
    assert admin.post("/settings/updates/dismiss", headers={"HX-Request": "true"}).status_code == 200
    assert "nouveauté)" not in admin.get("/").text and updates.news(on) == []
    # The administrator's devices get a notification too.
    from app.services import push

    sent = []
    monkeypatch.setattr(push, "notify_user", lambda session, config, user_id, title, body, url: sent.append((user_id, body, url)))
    updates._notify_admin(database_engine, on, [{"branch": "next", "ahead": 3, "subject": "New screen"}])
    assert sent == [(antoine.id, "Nouveautés sur next (3) : New screen", "/settings/updates")]


def test_watcher_thread_needs_the_feature_and_a_repository(repos, monkeypatch):
    calls = []
    monkeypatch.setattr(updates.threading, "Thread", lambda **kwargs: calls.append(kwargs) or SimpleNamespace(
        start=lambda: None, is_alive=lambda: True, join=lambda timeout=None: None))
    base = SimpleNamespace(self_update=True, admin_username="antoine", update_check_sec=30,
                           data_dir=repos.config.data_dir)
    updates.start_update_watcher(None, replace_ns(base, update_check_sec=0), repos.server)
    updates.start_update_watcher(None, replace_ns(base, self_update=False), repos.server)
    updates.start_update_watcher(None, base, repos.server / "missing")
    assert calls == []
    updates.start_update_watcher(None, base, repos.server)
    assert [call["name"] for call in calls] == ["update-watch"]
    updates.stop_update_watcher()


def replace_ns(namespace, **changes):
    return SimpleNamespace(**{**vars(namespace), **changes})
