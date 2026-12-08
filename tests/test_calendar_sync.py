"""Nextcloud (CalDAV) synchronization against an in-memory CalDAV server."""

import re
from datetime import date, datetime, timedelta
from urllib.parse import unquote, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session
from app.models import CalendarAccount, CalendarItem, Event, EventKind, Task, Tenant
from app.routes import calendar as calendar_routes
from app.routes import interactions, landlord, web
from app.services import calendar_sync
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user

HOME = "/remote.php/dav/calendars/alice/"


class FakeCalDav:
    """Just enough of a CalDAV server (Nextcloud layout) for the sync."""

    def __init__(self, calendars=None, password="secret", user="alice"):
        self.password = password
        self.user = user
        self.calendars = calendars or {}  # path -> {"name", "comps", "items": {path: (etag, data)}}
        self.requests = []
        self.counter = 0
        self.down = False

    def __call__(self, method, url, headers, body, timeout, verify=True):
        self.verify = verify
        if self.down:
            raise OSError("unreachable")
        path = unquote(urlsplit(url).path)
        self.requests.append((method, path))
        import base64
        expected = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        if headers.get("Authorization") != expected:
            return 401, {}, b""
        body = (body or b"").decode("utf-8")
        if method == "PROPFIND":
            if path != HOME:
                return 404, {}, b""
            responses = "".join(
                f"<d:response><d:href>{cal}</d:href><d:propstat><d:prop><d:displayname>{info['name']}</d:displayname>"
                f"<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><c:supported-calendar-component-set>"
                + "".join(f'<c:comp name="{comp}"/>' for comp in info["comps"])
                + "</c:supported-calendar-component-set></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
                for cal, info in self.calendars.items()
            )
            xml = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                   f"<d:response><d:href>{HOME}</d:href></d:response>{responses}</d:multistatus>")
            return 207, {}, xml.encode()
        if method == "MKCALENDAR":
            name = re.search(r"<d:displayname>(.*?)</d:displayname>", body).group(1)
            comps = re.findall(r'comp name="(\w+)"', body)
            self.calendars[path] = {"name": name, "comps": comps, "items": {}}
            return 201, {}, b""
        calendar = path.rsplit("/", 1)[0] + "/"
        if method == "PUT":
            self.counter += 1
            etag = f'"e{self.counter}"'
            self.calendars[calendar]["items"][path] = (etag, body)
            return 201, {"ETag": etag}, b""
        if method == "DELETE":
            existed = self.calendars.get(calendar, {"items": {}})["items"].pop(path, None)
            return (204 if existed else 404), {}, b""
        if method == "REPORT":
            items = self.calendars[path]["items"]
            out = []
            for href in re.findall(r"<d:href>(.*?)</d:href>", body):
                if href in items:
                    etag, data = items[href]
                    data = data.replace("&", "&amp;").replace("<", "&lt;")
                    out.append(f"<d:response><d:href>{href}</d:href><d:propstat><d:prop><d:getetag>{etag}</d:getetag>"
                               f"<c:calendar-data>{data}</c:calendar-data></d:prop>"
                               "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
                else:
                    out.append(f"<d:response><d:href>{href}</d:href><d:status>HTTP/1.1 404 Not Found</d:status></d:response>")
            xml = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                   + "".join(out) + "</d:multistatus>")
            return 207, {}, xml.encode()
        return 405, {}, b""

    def edit(self, path, transform):
        calendar = path.rsplit("/", 1)[0] + "/"
        etag, data = self.calendars[calendar]["items"][path]
        self.counter += 1
        self.calendars[calendar]["items"][path] = (f'"e{self.counter}"', transform(data))

    def items(self, calendar):
        return self.calendars[calendar]["items"]


def _setup(session, **account_values):
    user = create_user(session, "Alice")
    home = create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": "Appart", "address": "12 rue des Lilas, Toulouse"}, user, session))
    account = CalendarAccount(user_id=user.id, server_url="https://cloud.example.fr", username="alice",
                              app_password="secret", app_url="http://pi.local:8000", **account_values)
    session.add(account)
    session.commit()
    return user, home, account


TODAY = date(2026, 12, 5)


def _fill(session, home):
    event = Event(property_id=home.id, kind=EventKind.WORKS, date=date(2026, 12, 20), title="Chaudière",
                  description="Entretien annuel")
    task = Task(property_id=home.id, title="Relancer le syndic", due_date=date(2026, 12, 10))
    tenant = Tenant(property_id=home.id, name="Martin", rent_cents=50000, charges_cents=5000, deposit_cents=0,
                    lease_start=date(2024, 3, 1), lease_end=date(2027, 2, 28))
    session.add_all([event, task, tenant])
    session.commit()
    return event, task, tenant


def test_first_sync_creates_the_calendar_and_sends_everything(session):
    _user, home, account = _setup(session)
    event, task, _tenant = _fill(session, home)
    server = FakeCalDav()

    summary = calendar_sync.sync_account(session, account, transport=server, today=TODAY)

    calendar = "/remote.php/dav/calendars/alice/gestion-immobiliere/"
    assert server.calendars[calendar]["name"] == "Gestion immobilière"
    assert set(server.calendars[calendar]["comps"]) == {"VEVENT", "VTODO"}  # one calendar for both
    assert account.events_href == account.tasks_href == calendar
    items = server.items(calendar)
    uids = sorted(path.rsplit("/", 1)[1] for path in items)
    assert f"event-{event.id}.ics" in uids and f"task-{task.id}.ics" in uids
    assert any(uid.startswith("lease-end-") for uid in uids) and any(uid.startswith("revision-") for uid in uids)
    assert summary["sent"] == len(items)
    event_data = items[f"{calendar}event-{event.id}.ics"][1]
    assert "SUMMARY:Chaudière — Appart" in event_data and "DTSTART;VALUE=DATE:20261220" in event_data
    assert "LOCATION:12 rue des Lilas\\, Toulouse" in event_data
    assert "http://pi.local:8000/properties/" in event_data.replace("\r\n ", "")
    task_data = items[f"{calendar}task-{task.id}.ics"][1]
    assert "BEGIN:VTODO" in task_data and "DUE;VALUE=DATE:20261210" in task_data and "STATUS:NEEDS-ACTION" in task_data
    assert account.last_sync_at is not None and account.last_error is None

    # Nothing changed: nothing is sent again (only the tasks are read back).
    server.requests.clear()
    summary = calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert summary == {"sent": 0, "deleted": 0, "from_nextcloud": 0}
    assert [method for method, _path in server.requests] == ["REPORT"]


def test_changes_in_the_app_are_sent_and_removed_items_deleted(session):
    _user, home, account = _setup(session)
    event, task, tenant = _fill(session, home)
    server = FakeCalDav()
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    calendar = account.events_href

    event.title = "Chaudière (report)"
    session.add(event)
    session.delete(tenant)
    session.commit()
    summary = calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert summary["sent"] == 1 and summary["deleted"] >= 2  # lease end + revision
    assert "Chaudière (report)" in server.items(calendar)[f"{calendar}event-{event.id}.ics"][1]
    assert not any("lease-end" in path for path in server.items(calendar))

    account.sync_deadlines = False
    account.sync_events = False
    session.add(account)
    session.commit()
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert list(server.items(calendar)) == [f"{calendar}task-{task.id}.ics"]


def test_tasks_ticked_renamed_or_deleted_in_nextcloud_come_back(session):
    _user, home, account = _setup(session)
    _event, task, _tenant = _fill(session, home)
    other = Task(property_id=home.id, title="Ramoner")
    session.add(other)
    session.commit()
    server = FakeCalDav()
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    calendar = account.tasks_href
    path = f"{calendar}task-{task.id}.ics"

    server.edit(path, lambda data: data.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED\r\nCOMPLETED:20261204T080000Z")
                .replace("SUMMARY:Relancer le syndic — Appart", "SUMMARY:Relancer le syndic par mail — Appart")
                .replace("DUE;VALUE=DATE:20261210", "DUE;VALUE=DATE:20261215"))
    server.items(calendar).pop(f"{calendar}task-{other.id}.ics")  # deleted in Nextcloud
    summary = calendar_sync.sync_account(session, account, transport=server, today=TODAY)

    session.refresh(task)
    session.refresh(other)
    assert task.done_at == datetime(2026, 12, 4, 8, 0)
    assert task.title == "Relancer le syndic par mail" and task.due_date == date(2026, 12, 15)
    assert other.done_at is not None  # deleted in Nextcloud = done here
    assert summary["from_nextcloud"] == 2
    assert "STATUS:COMPLETED" in server.items(calendar)[f"{calendar}task-{other.id}.ics"][1]

    # Re-opened in Nextcloud.
    server.edit(path, lambda data: data.replace("STATUS:COMPLETED", "STATUS:NEEDS-ACTION").replace(
        "PERCENT-COMPLETE:100\r\n", ""))
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    session.refresh(task)
    assert task.done_at is None


def test_existing_calendars_are_reused_and_checked(session):
    _user, home, account = _setup(session, events_calendar="Perso", tasks_calendar="Tâches")
    _fill(session, home)
    server = FakeCalDav({
        f"{HOME}personal/": {"name": "Perso", "comps": ["VEVENT"], "items": {}},
        f"{HOME}tasks/": {"name": "taches", "comps": ["VTODO"], "items": {}},
    })
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert account.events_href == f"{HOME}personal/" and account.tasks_href == f"{HOME}tasks/"
    assert all("task-" not in path for path in server.items(f"{HOME}personal/"))
    assert all("task-" in path for path in server.items(f"{HOME}tasks/"))

    # A calendar that does not accept tasks is refused with a clear message.
    account.tasks_calendar, account.tasks_href = "Perso", None
    session.add(account)
    session.commit()
    with pytest.raises(calendar_sync.CalDavError, match="n’accepte pas les tâches"):
        calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert "n’accepte pas" in account.last_error


def test_errors_are_explained_and_recorded(session):
    _user, home, account = _setup(session)
    with pytest.raises(calendar_sync.CalDavError, match="identifiant et le mot de passe"):
        calendar_sync.sync_account(session, account, transport=FakeCalDav(password="other"), today=TODAY)
    assert account.last_error and account.last_error_at
    down = FakeCalDav()
    down.down = True
    with pytest.raises(calendar_sync.CalDavError, match="injoignable"):
        calendar_sync.sync_account(session, account, transport=down, today=TODAY)
    account.username = "bob"
    with pytest.raises(calendar_sync.CalDavError, match="introuvables"):
        calendar_sync.sync_account(session, account, transport=FakeCalDav(user="bob"), today=TODAY)


def test_server_url_layouts():
    account = CalendarAccount(user_id=1, server_url="https://example.fr/nextcloud", username="jean.dupont@mail.fr")
    assert calendar_sync.Client(account).home == "https://example.fr/nextcloud/remote.php/dav/calendars/jean.dupont%40mail.fr/"
    account.server_url = "https://cloud.example.fr/remote.php/dav/calendars/jean/perso/"
    assert calendar_sync.Client(account).home == "https://cloud.example.fr/remote.php/dav/calendars/jean.dupont%40mail.fr/"
    with pytest.raises(ValueError):
        calendar_sync.validate_server_url("ftp://cloud.example.fr")
    with pytest.raises(ValueError):
        calendar_sync.validate_server_url("https://alice:pw@cloud.example.fr")


def test_parse_vtodo_unfolds_and_unescapes():
    data = ("BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nUID:task-1\r\nSUMMARY:Appeler\\, puis relancer le pro\r\n"
            " priétaire — Appart\r\nDUE:20270102T090000Z\r\nSTATUS:COMPLETED\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")
    values = calendar_sync.parse_vtodo(data)
    assert values == {"done": True, "completed": None, "summary": "Appeler, puis relancer le propriétaire — Appart",
                      "due": date(2027, 1, 2)}


@pytest.fixture
def client(session):
    app = FastAPI()
    for router in (web.router, landlord.router, interactions.router, calendar_routes.router):
        app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: (yield session)
    return TestClient(app)


def test_settings_and_agenda_routes(session, client, monkeypatch):
    user = create_user(session, "Alice")
    other = create_user(session, "Bob")
    home = create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": "Appart", "address": "Toulouse"}, user, session))
    server = FakeCalDav()
    monkeypatch.setattr(calendar_sync, "http_transport", server)
    client.cookies.set("current_user_id", str(user.id))

    page = client.get("/settings/account")
    assert "Nextcloud : agenda, tâches et contacts" in page.text and "Connecter mon agenda" in page.text
    response = client.post("/settings/calendar", data={"server_url": "cloud.example.fr", "username": "alice",
                                                       "app_password": "secret"})
    assert response.status_code == 400 and "https://cloud.exemple.fr" in response.text
    response = client.post("/settings/calendar", data={
        "server_url": "https://cloud.example.fr", "username": "alice", "app_password": "sec ret",
        "events_calendar": "Gestion immobilière", "tasks_calendar": "Gestion immobilière",
        "sync_events": "1", "sync_deadlines": "1", "sync_tasks": "1"})
    assert response.status_code == 200 and "Agenda Nextcloud connecté" in response.text
    account = session.exec(select(CalendarAccount)).one()
    assert account.app_password == "secret" and account.app_url == "http://testserver"
    assert "secret" not in client.get("/settings/account").text  # never shown back

    # Manual creation from the agenda page.
    response = client.post("/agenda/tasks", data={"property_id": home.id, "title": "Changer le joint",
                                                  "due_date": "2026-12-12"}, follow_redirects=False)
    assert response.headers["location"] == "/agenda?added=task"
    response = client.post("/agenda/events", data={"property_id": home.id, "title": "Visite", "kind": "other",
                                                   "date": "2026-12-18"}, follow_redirects=False)
    assert response.headers["location"] == "/agenda?added=event"
    assert "error=" in client.post("/agenda/events", data={"property_id": home.id, "title": "",
                                                           "kind": "other", "date": "2026-12-18"},
                                   follow_redirects=False).headers["location"]
    page = client.get("/agenda?added=task")
    assert "Synchroniser avec Nextcloud" in page.text and "Changer le joint" in page.text
    response = client.post("/settings/calendar/sync", data={"next": "/agenda"}, follow_redirects=False)
    assert response.headers["location"] == "/agenda?synced=1"
    calendar = account.events_href
    assert any("task-" in path for path in server.items(calendar))
    assert len([path for path in server.items(calendar) if "event-" in path]) == 1
    assert "Connexion réussie" in client.post("/settings/calendar/test").text

    # Keep the stored password when the field is left empty.
    client.post("/settings/calendar", data={"server_url": "https://cloud.example.fr", "username": "alice",
                                            "app_password": "", "sync_tasks": "1"})
    session.refresh(account)
    assert account.app_password == "secret" and not account.sync_events

    # Another user cannot add to Alice's property; disconnecting keeps Nextcloud as is.
    client.cookies.set("current_user_id", str(other.id))
    assert client.post("/agenda/tasks", data={"property_id": home.id, "title": "x"}).status_code == 404
    assert client.post("/settings/calendar/sync").text.count("Configurez d’abord") == 1
    client.cookies.set("current_user_id", str(user.id))
    client.post("/settings/calendar/delete")
    assert session.exec(select(CalendarAccount)).first() is None
    assert session.exec(select(CalendarItem)).first() is None
    assert server.items(calendar)  # nothing deleted remotely


def test_changes_that_trigger_a_sync():
    from app.main import _CALENDAR_CHANGES

    for path in ("/properties/new", "/properties/3/events", "/properties/3/tasks/7/done", "/properties/3/tenants/2",
                 "/properties/3/edit", "/agenda/tasks", "/settings/calendar"):
        assert _CALENDAR_CHANGES.match(path), path
    for path in ("/documents/upload", "/properties/3/photos", "/settings/mail"):
        assert not _CALENDAR_CHANGES.match(path), path


def test_calendar_found_by_the_name_in_its_url(session):
    _user, home, account = _setup(session, events_calendar="gestion-locative", tasks_calendar="gestion-locative")
    _fill(session, home)
    server = FakeCalDav({f"{HOME}gestion-locative/": {"name": "Locations 🏠", "comps": ["VEVENT", "VTODO"],
                                                     "items": {}}})
    calendar_sync.sync_account(session, account, transport=server, today=TODAY)
    assert account.events_href == account.tasks_href == f"{HOME}gestion-locative/"
    assert len(server.calendars) == 1 and server.items(f"{HOME}gestion-locative/")


def test_network_errors_are_explained():
    import socket
    import ssl
    from urllib.error import URLError

    message = calendar_sync.network_error_message
    assert "DNS" in message(URLError(socket.gaierror(-2, "Name or service not known")), "nextcloud.lan")
    cert = ssl.SSLCertVerificationError(1, "certificate verify failed")
    cert.verify_message = "self-signed certificate"
    assert "auto-signé" in message(URLError(cert), "nextcloud.lan")
    assert "refuse la connexion" in message(URLError(ConnectionRefusedError(111, "refused")), "nextcloud.lan")
    assert "délai dépassé" in message(TimeoutError("timed out"), "nextcloud.lan")



def test_self_signed_certificate_can_be_accepted(session):
    _user, home, account = _setup(session)
    server = FakeCalDav()
    calendar_sync.check_connection(account, transport=server)
    assert server.verify is True  # checked by default
    values = calendar_sync.parse_account_form({"server_url": "https://nextcloud.lan", "username": "alice",
                                               "allow_insecure_tls": "1"}, account)
    assert values["allow_insecure_tls"] is True
    account.allow_insecure_tls = True
    calendar_sync.check_connection(account, transport=server)
    assert server.verify is False

    import ssl
    from urllib.error import URLError

    cert = ssl.SSLCertVerificationError(1, "certificate verify failed")
    cert.verify_message = "self-signed certificate"
    assert "Accepter un certificat non vérifié" in calendar_sync.network_error_message(URLError(cert), "nextcloud.lan")


def test_http_transport_skips_verification_only_when_asked(monkeypatch):
    seen = {}

    class Response:
        status, headers = 207, {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b""

    def fake_urlopen(request, timeout, context):
        seen["context"] = context
        return Response()

    monkeypatch.setattr(calendar_sync, "urlopen", fake_urlopen)
    calendar_sync.http_transport("PROPFIND", "https://nextcloud.lan/", {}, None, 5)
    assert seen["context"] is None
    calendar_sync.http_transport("PROPFIND", "https://nextcloud.lan/", {}, None, 5, verify=False)
    assert seen["context"].verify_mode == __import__("ssl").CERT_NONE and not seen["context"].check_hostname
