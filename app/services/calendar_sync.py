"""Copy the agenda and the tasks to each user's Nextcloud calendar (CalDAV).

What is sent, for the user's (non archived) properties:

* events of the properties (from one year ago) -> VEVENT, all day;
* automatic deadlines: lease ends, deposit returns, rent revisions -> VEVENT;
* tasks (open ones and those done in the last 90 days) -> VTODO.

Events and deadlines go one way (the app is the reference). Tasks go both
ways: a task ticked, re-opened, renamed or re-dated in Nextcloud is updated
in the app at the next synchronization; a task deleted in Nextcloud is
marked as done in the app. Only what changed is sent (content hash), and
items that disappear from the app are deleted from Nextcloud.

Plain CalDAV over HTTP(S) with the standard library: works with Nextcloud
and any CalDAV server. The calendar is found by its name, or created.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import socket
import ssl
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

from sqlmodel import Session, select

from app.models import (
    CalendarAccount,
    CalendarItem,
    Event,
    Property,
    PropertyMember,
    Task,
    User,
)
from app.services.agenda import _fold, _ics_escape, ics_span, reply_days, upcoming
from app.services.text import normalize
from app.services.formatting import s

logger = logging.getLogger(__name__)

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}
EVENTS_SINCE_DAYS = 365
DEADLINE_HORIZON_DAYS = 400
DONE_TASKS_DAYS = 90
DEBOUNCE_SECONDS = 3


class CalDavError(Exception):
    """A problem worth showing to the user (French, no secret inside)."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------- settings


def validate_server_url(raw: str) -> str:
    url = (raw or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Indiquez l’adresse de votre Nextcloud, par exemple https://cloud.exemple.fr")
    if parts.username or parts.password:
        raise ValueError("N’écrivez pas l’identifiant ni le mot de passe dans l’adresse.")
    if len(url) > 500:
        raise ValueError("Adresse trop longue.")
    return url.rstrip("/")


def parse_account_form(form, existing: CalendarAccount | None = None) -> dict:
    values = {
        "server_url": validate_server_url(str(form.get("server_url", ""))),
        "username": str(form.get("username", "")).strip(),
        "events_calendar": str(form.get("events_calendar", "")).strip() or "Gestion immobilière",
        "tasks_calendar": str(form.get("tasks_calendar", "")).strip() or "Gestion immobilière",
        "sync_events": form.get("sync_events") == "1",
        "sync_deadlines": form.get("sync_deadlines") == "1",
        "sync_tasks": form.get("sync_tasks") == "1",
        "allow_insecure_tls": form.get("allow_insecure_tls") == "1",
        "contacts_addressbook": str(form.get("contacts_addressbook", "")).strip() or None,
    }
    if values["contacts_addressbook"] and len(values["contacts_addressbook"]) > 100:
        raise ValueError("Le nom du carnet d’adresses ne peut pas dépasser 100 caractères.")
    if not values["username"] or len(values["username"]) > 254:
        raise ValueError("Indiquez votre identifiant Nextcloud.")
    for field in ("events_calendar", "tasks_calendar"):
        if len(values[field]) > 100:
            raise ValueError("Le nom d’un agenda ne peut pas dépasser 100 caractères.")
    password = "".join(str(form.get("app_password", "")).split())
    if password:
        if len(password) > 200:
            raise ValueError("Mot de passe trop long.")
        values["app_password"] = password
    elif existing is None or not existing.app_password:
        raise ValueError("Indiquez le mot de passe d’application créé dans Nextcloud.")
    if existing is not None and (
        values["server_url"] != existing.server_url or values["username"] != existing.username
    ):
        values["events_href"] = values["tasks_href"] = None  # another server: find the calendars again
        values["contacts_href"] = None
    if existing is not None:
        if normalize(values["events_calendar"]) != normalize(existing.events_calendar):
            values["events_href"] = None
        if normalize(values["tasks_calendar"]) != normalize(existing.tasks_calendar):
            values["tasks_href"] = None
        if normalize(values["contacts_addressbook"] or "") != normalize(existing.contacts_addressbook or ""):
            values["contacts_href"] = None
    return values


def get_account(session: Session, user_id: int) -> CalendarAccount | None:
    return session.exec(select(CalendarAccount).where(CalendarAccount.user_id == user_id)).first()


# ---------------------------------------------------------------- transport


def http_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: int,
                   verify: bool = True):
    """(status, headers, body) of one HTTP request; HTTP errors are returned too.
    verify=False accepts any HTTPS certificate (self-signed local servers)."""
    request = Request(url, data=body, method=method, headers=headers)
    context = None
    if not verify and url.startswith("https:"):
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urlopen(request, timeout=timeout, context=context) as response:  # noqa: S310 (user's own server)
            return response.status, dict(response.headers.items()), response.read()
    except HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, exc.read() if exc.fp else b""


def network_error_message(exc: BaseException, host: str) -> str:
    """Explain in French why the Nextcloud server could not be reached."""
    reason = exc.reason if isinstance(exc, URLError) and isinstance(exc.reason, BaseException) else exc
    if isinstance(reason, socket.gaierror):
        return (f"Le nom « {host} » n’est pas reconnu par la machine qui fait tourner l’application "
                "(problème DNS). Vérifiez qu’elle utilise bien votre serveur DNS local (Pi-hole), "
                "ou indiquez l’adresse IP du serveur Nextcloud.")
    if isinstance(reason, ssl.SSLCertVerificationError):
        return (f"Le certificat HTTPS de « {host} » n’est pas reconnu ({reason.verify_message or 'certificat refusé'}). "
                "Un certificat auto-signé n’est pas accepté : utilisez un certificat valide (par exemple "
                "Let’s Encrypt), ajoutez votre autorité de certification à la machine de l’application, ou cochez "
                "« Accepter un certificat non vérifié » dans les réglages de l’agenda.")
    if isinstance(reason, ssl.SSLError):
        return f"La connexion HTTPS avec « {host} » a échoué ({reason}). Essayez l’adresse en http:// ?"
    if isinstance(reason, ConnectionRefusedError):
        return (f"« {host} » refuse la connexion : le serveur est arrêté, ou le port n’est pas le bon "
                "(précisez-le dans l’adresse, par exemple https://serveur:8443).")
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return (f"« {host} » ne répond pas (délai dépassé) : serveur arrêté, pare-feu, ou machine "
                "de l’application sur un autre réseau.")
    return f"Le serveur Nextcloud « {host} » est injoignable ({reason})."


class Client:
    def __init__(self, account: CalendarAccount, *, timeout: int = 20, transport=None):
        self.account = account
        self.timeout = timeout
        self.transport = transport or http_transport
        parts = urlsplit(account.server_url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        path = parts.path.rstrip("/")
        marker = path.find("/remote.php/dav")
        dav = path[: marker + len("/remote.php/dav")] if marker >= 0 else path + "/remote.php/dav"
        self.home = f"{self.origin}{dav}/calendars/{quote(account.username, safe='')}/"

    def url(self, href: str) -> str:
        return urljoin(self.origin + "/", href)

    def request(self, method: str, url: str, body: str | bytes | None = None,
                headers: dict | None = None, ok=(200, 201, 204, 207)):
        from app.services import demo

        if demo.active():
            raise CalDavError(demo.OFFLINE)
        if isinstance(body, str):
            body = body.encode("utf-8")
        token = base64.b64encode(
            f"{self.account.username}:{self.account.app_password or ''}".encode("utf-8")
        ).decode("ascii")
        all_headers = {"Authorization": f"Basic {token}", "User-Agent": "GestionImmobiliere-CalDAV"}
        all_headers.update(headers or {})
        try:
            extra = {"verify": False} if self.account.allow_insecure_tls else {}
            status, response_headers, data = self.transport(method, url, all_headers, body, self.timeout, **extra)
        except (URLError, OSError, TimeoutError) as exc:
            logger.warning("CalDAV %s %s failed: %r", method, url, exc)
            raise CalDavError(network_error_message(exc, urlsplit(url).hostname or "")) from exc
        if status in (401, 403):
            raise CalDavError(
                "Nextcloud refuse la connexion : vérifiez l’identifiant et le mot de passe d’application."
            )
        if status not in ok:
            raise CalDavError(f"Réponse inattendue du serveur Nextcloud (code {status}).")
        return status, {key.lower(): value for key, value in response_headers.items()}, data

    # -- calendars

    def calendars(self) -> list[dict]:
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            "<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/>"
            "</d:prop></d:propfind>"
        )
        try:
            _status, _headers, data = self.request(
                "PROPFIND", self.home, body,
                {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}, ok=(207,),
            )
        except CalDavError as exc:
            if "code 404" in str(exc):
                raise CalDavError(
                    "Agendas introuvables à cette adresse : indiquez l’adresse de votre Nextcloud "
                    "(par exemple https://cloud.exemple.fr) et votre identifiant exact."
                ) from exc
            raise
        result = []
        for response in _xml(data).findall("d:response", NS):
            href = response.findtext("d:href", default="", namespaces=NS)
            prop = response.find("d:propstat/d:prop", NS)
            if prop is None or prop.find("d:resourcetype/c:calendar", NS) is None:
                continue
            components = {
                item.get("name", "").upper()
                for item in prop.findall("c:supported-calendar-component-set/c:comp", NS)
            } or {"VEVENT", "VTODO"}
            name = prop.findtext("d:displayname", default="", namespaces=NS) or href.rstrip("/").rsplit("/", 1)[-1]
            result.append({"href": href if href.endswith("/") else href + "/", "name": name,
                           "components": components})
        return result

    def make_calendar(self, name: str, components: set[str], taken: set[str]) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", normalize(name)).strip("-") or "agenda"
        candidate, number = slug, 1
        while candidate in taken:
            number += 1
            candidate = f"{slug}-{number}"
        comps = "".join(f'<c:comp name="{item}"/>' for item in sorted(components))
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
            f"<d:displayname>{_xml_escape(name)}</d:displayname>"
            f"<c:supported-calendar-component-set>{comps}</c:supported-calendar-component-set>"
            "</d:prop></d:set></c:mkcalendar>"
        )
        url = f"{self.home}{candidate}/"
        self.request("MKCALENDAR", url, body, {"Content-Type": "application/xml; charset=utf-8"}, ok=(201,))
        return urlsplit(url).path

    # -- items

    def put(self, href: str, ics: str) -> str | None:
        _status, headers, _data = self.request(
            "PUT", self.url(href), ics, {"Content-Type": "text/calendar; charset=utf-8"}, ok=(200, 201, 204),
        )
        return headers.get("etag")

    def delete(self, href: str) -> None:
        self.request("DELETE", self.url(href), ok=(200, 204, 404, 410))

    def multiget(self, calendar_href: str, hrefs: list[str]) -> dict[str, tuple[str | None, str | None]]:
        """{href: (etag, calendar data)}; (None, None) when gone."""
        if not hrefs:
            return {}
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:prop><d:getetag/><c:calendar-data/></d:prop>"
            + "".join(f"<d:href>{_xml_escape(href)}</d:href>" for href in hrefs)
            + "</c:calendar-multiget>"
        )
        _status, _headers, data = self.request(
            "REPORT", self.url(calendar_href), body,
            {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}, ok=(207,),
        )
        found: dict[str, tuple[str | None, str | None]] = {}
        for response in _xml(data).findall("d:response", NS):
            href = response.findtext("d:href", default="", namespaces=NS)
            prop = None
            for propstat in response.findall("d:propstat", NS):
                if " 200 " in (propstat.findtext("d:status", default="", namespaces=NS) + " "):
                    prop = propstat.find("d:prop", NS)
            if prop is None:
                found[href] = (None, None)
                continue
            found[href] = (
                prop.findtext("d:getetag", default=None, namespaces=NS),
                prop.findtext("c:calendar-data", default=None, namespaces=NS),
            )
        return {_same(href): value for href, value in found.items()}


def _xml(data: bytes) -> ET.Element:
    if b"<!DOCTYPE" in data[:500] or b"<!ENTITY" in data:
        raise CalDavError("Réponse du serveur Nextcloud illisible.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise CalDavError("Réponse du serveur Nextcloud illisible.") from exc


def _xml_escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _path(href: str) -> str:
    return urlsplit(href).path if "://" in href else href


def _same(href: str) -> str:
    """Comparable form of an href (servers may encode it differently)."""
    return unquote(_path(href)).rstrip("/")


# ---------------------------------------------------------------- iCalendar


def _stamp() -> str:
    return _utcnow().strftime("%Y%m%dT%H%M%SZ")


def _calendar(lines: list[str]) -> str:
    body = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Gestion immobiliere//CalDAV//FR", *lines, "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in body) + "\r\n"


def _link(account: CalendarAccount, path: str) -> str:
    return (account.app_url or "").rstrip("/") + path if account.app_url else ""


def event_ics(uid: str, day: date, title: str, property_: Property, detail: str | None, link: str,
              start_time: str | None = None, end_time: str | None = None, location: str | None = None,
              people: str | None = None, checklist: dict | None = None) -> str:
    from app.services import checklists

    description = "\n".join(part for part in (
        detail, f"Avec : {people}" if people else "", checklists.text(checklist) if checklist else "", link) if part)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_stamp()}",
        *ics_span(day, start_time, end_time),
        f"SUMMARY:{_ics_escape(title + ' — ' + property_.name)}",
        f"LOCATION:{_ics_escape(location or property_.address)}",
        f"CATEGORIES:{_ics_escape(property_.name)}",
        # A timed appointment shows as busy; an all-day reminder does not.
        "TRANSP:OPAQUE" if start_time else "TRANSP:TRANSPARENT",
    ]
    if description:
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
    lines += checklists.ics_alarms({"title": title, "time": start_time, "checklist": checklist})
    lines.append("END:VEVENT")
    return _calendar(lines)


def task_ics(uid: str, task: Task, property_: Property, link: str) -> str:
    lines = [
        "BEGIN:VTODO",
        f"UID:{uid}",
        f"DTSTAMP:{_stamp()}",
        f"SUMMARY:{_ics_escape(task.title + ' — ' + property_.name)}",
        f"CATEGORIES:{_ics_escape(property_.name)}",
    ]
    if task.due_date and task.due_time:
        lines.append(f"DUE:{task.due_date.strftime('%Y%m%d')}T{task.due_time.replace(':', '')}00")
    elif task.due_date:
        lines.append(f"DUE;VALUE=DATE:{task.due_date.strftime('%Y%m%d')}")
    if task.location:
        lines.append(f"LOCATION:{_ics_escape(task.location)}")
    if task.done_at:
        lines += ["STATUS:COMPLETED", "PERCENT-COMPLETE:100",
                  f"COMPLETED:{task.done_at.strftime('%Y%m%dT%H%M%SZ')}"]
    else:
        lines.append("STATUS:NEEDS-ACTION")
    description = "\n".join(part for part in (task.notes, f"Avec : {task.people}" if task.people else "", link) if part)
    if description:
        lines.append(f"DESCRIPTION:{_ics_escape(description)}")
    lines.append("END:VTODO")
    return _calendar(lines)


def content_hash(ics: str) -> str:
    stable = "\n".join(line for line in ics.split("\r\n") if not line.startswith("DTSTAMP:"))
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def parse_vtodo(data: str) -> dict:
    """STATUS, COMPLETED, SUMMARY and DUE of the first VTODO."""
    text = re.sub(r"\r?\n[ \t]", "", data or "")
    values: dict[str, str] = {}
    inside = False
    for line in text.splitlines():
        if line == "BEGIN:VTODO":
            inside = True
        elif line == "END:VTODO":
            break
        elif inside and ":" in line:
            name, value = line.split(":", 1)
            key = name.split(";", 1)[0].upper()
            values.setdefault(key, value)
    due = None
    raw_due = values.get("DUE", "")
    if re.match(r"^\d{8}", raw_due):
        due = date(int(raw_due[:4]), int(raw_due[4:6]), int(raw_due[6:8]))
    completed = None
    raw_completed = values.get("COMPLETED", "")
    if re.match(r"^\d{8}T\d{6}", raw_completed):
        completed = datetime.strptime(raw_completed[:15], "%Y%m%dT%H%M%S")
    summary = (
        values.get("SUMMARY", "").replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    )
    status = values.get("STATUS", "NEEDS-ACTION").upper()
    return {"done": status == "COMPLETED" or values.get("PERCENT-COMPLETE") == "100",
            "completed": completed, "summary": summary.strip(), "due": due}


# ---------------------------------------------------------------- desired state


def _user_properties(session: Session, user_id: int) -> list[Property]:
    return list(session.exec(
        select(Property)
        .join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(PropertyMember.user_id == user_id, Property.archived.is_(False))
    ).all())


def desired_items(session: Session, account: CalendarAccount, today: date | None = None) -> dict[str, dict]:
    """{uid: {kind, ics, source_id}} of what the user's calendars should hold."""
    today = today or date.today()
    properties = _user_properties(session, account.user_id)
    by_id = {item.id: item for item in properties}
    ids = list(by_id)
    items: dict[str, dict] = {}
    if not ids:
        return items
    from app.services import checklists

    if account.sync_events:
        events = session.exec(
            select(Event).where(Event.property_id.in_(ids), Event.date >= today - timedelta(days=EVENTS_SINCE_DAYS))
        ).all()
        # The list of things to do and bring (services/checklists.py), only for coming events.
        lists = {item["uid"]: item["checklist"] for item in checklists.attach(session, account.user_id, [
            {"uid": f"event-{event.id}", "kind": "event", "title": event.title,
             "event_kind": getattr(event.kind, "value", event.kind)} for event in events if event.date >= today])}
        for event in events:
            uid = f"event-{event.id}@gestion-immobiliere"
            items[uid] = {"kind": "event", "source_id": event.id, "ics": event_ics(
                uid, event.date, event.title, by_id[event.property_id], event.description,
                _link(account, f"/properties/{event.property_id}#sec-events"),
                event.start_time, event.end_time, event.location, event.people,
                checklist=lists.get(f"event-{event.id}"))}
    if account.sync_deadlines:
        deadlines = [item for item in upcoming(session, properties, today, horizon_days=DEADLINE_HORIZON_DAYS,
                                             reply_days=reply_days(session.get(User, account.user_id)))
                     if item["kind"] not in {"event", "task"}]
        for item in checklists.attach(session, account.user_id, deadlines):
            uid = f"{item['uid']}@gestion-immobiliere"
            items[uid] = {"kind": "deadline", "source_id": None, "ics": event_ics(
                uid, item["date"], item["title"], by_id[item["property_id"]], item["detail"],
                _link(account, item["url"]), item.get("time"), item.get("end_time"), item.get("location"),
                item.get("people"), checklist=item["checklist"])}
    if account.sync_tasks:
        since = _utcnow() - timedelta(days=DONE_TASKS_DAYS)
        for task in session.exec(
            select(Task).where(Task.property_id.in_(ids), (Task.done_at.is_(None)) | (Task.done_at >= since))
        ).all():
            uid = f"task-{task.id}@gestion-immobiliere"
            items[uid] = {"kind": "task", "source_id": task.id, "ics": task_ics(
                uid, task, by_id[task.property_id], _link(account, f"/properties/{task.property_id}#sec-tasks"))}
    return items


# ---------------------------------------------------------------- sync


def _resolve_calendars(client: Client, session: Session, account: CalendarAccount) -> None:
    needs_events = (account.sync_events or account.sync_deadlines) and not account.events_href
    needs_tasks = account.sync_tasks and not account.tasks_href
    if not (needs_events or needs_tasks):
        return
    calendars = client.calendars()
    taken = {item["href"].rstrip("/").rsplit("/", 1)[-1] for item in calendars}
    same = normalize(account.events_calendar) == normalize(account.tasks_calendar)

    def find(name: str, component: str) -> str | None:
        for item in calendars:
            slug = unquote(item["href"].rstrip("/").rsplit("/", 1)[-1])
            # Match the displayed name, or the last part of the calendar's URL.
            if normalize(name) in (normalize(item["name"]), normalize(slug)):
                if component not in item["components"]:
                    kind = "les événements" if component == "VEVENT" else "les tâches"
                    raise CalDavError(f"L’agenda « {item['name']} » de Nextcloud n’accepte pas {kind} : "
                                      "choisissez un autre nom dans Mes réglages.")
                return _path(item["href"])
        return None

    if needs_events:
        account.events_href = find(account.events_calendar, "VEVENT") or client.make_calendar(
            account.events_calendar, {"VEVENT", "VTODO"} if same else {"VEVENT"}, taken)
        taken.add(account.events_href.rstrip("/").rsplit("/", 1)[-1])
    if needs_tasks:
        if same and account.events_href:
            # The shared calendar must accept tasks too (raises otherwise).
            account.tasks_href = find(account.tasks_calendar, "VTODO") or account.events_href
        else:
            account.tasks_href = find(account.tasks_calendar, "VTODO") or client.make_calendar(
                account.tasks_calendar, {"VTODO"}, taken)
    session.add(account)
    session.commit()


def _pull_tasks(client: Client, session: Session, account: CalendarAccount, stored: dict[str, CalendarItem]) -> int:
    """Apply the changes made in Nextcloud to the app's tasks."""
    task_items = [item for item in stored.values() if item.kind == "task"]
    if not task_items or not account.tasks_href:
        return 0
    remote = client.multiget(account.tasks_href, [item.href for item in task_items])
    changed = 0
    for item in task_items:
        if _same(item.href) not in remote:
            continue
        etag, data = remote[_same(item.href)]
        task_id = int(item.uid.split("-", 1)[1].split("@", 1)[0])
        task = session.get(Task, task_id)
        if task is None:
            continue
        if etag is None:  # deleted in Nextcloud: the task is considered done
            if task.done_at is None:
                task.done_at = _utcnow()
                session.add(task)
                changed += 1
            session.delete(item)
            continue
        if etag == item.etag or not data:
            continue
        values = parse_vtodo(data)
        property_ = session.get(Property, task.property_id)
        suffix = f" — {property_.name}" if property_ else ""
        title = values["summary"][: -len(suffix)] if suffix and values["summary"].endswith(suffix) else values["summary"]
        if values["done"] and task.done_at is None:
            task.done_at = values["completed"] or _utcnow()
        elif not values["done"] and task.done_at is not None:
            task.done_at = None
        if title and title[:200] != task.title:
            task.title = title[:200]
        task.due_date = values["due"]
        item.etag = etag
        session.add_all([task, item])
        changed += 1
    session.commit()
    return changed


def sync_account(session: Session, account: CalendarAccount, *, timeout: int = 20, transport=None,
                 today: date | None = None) -> dict:
    """One full synchronization of a user's calendar; errors are recorded on
    the account and raised as CalDavError."""
    client = Client(account, timeout=timeout, transport=transport)
    summary = {"sent": 0, "deleted": 0, "from_nextcloud": 0}
    try:
        _resolve_calendars(client, session, account)
        stored = {item.uid: item for item in session.exec(
            select(CalendarItem).where(CalendarItem.account_id == account.id)).all()}
        summary["from_nextcloud"] = _pull_tasks(client, session, account, stored)
        stored = {item.uid: item for item in session.exec(
            select(CalendarItem).where(CalendarItem.account_id == account.id)).all()}
        wanted = desired_items(session, account, today)
        for uid, item in wanted.items():
            calendar_href = account.tasks_href if item["kind"] == "task" else account.events_href
            href = f"{calendar_href}{quote(uid.split('@', 1)[0])}.ics"
            digest = content_hash(item["ics"])
            record = stored.get(uid)
            if record is not None and record.content_hash == digest and record.href == href:
                continue
            if record is not None and record.href != href:
                client.delete(record.href)
            etag = client.put(href, item["ics"])
            record = record or CalendarItem(account_id=account.id, uid=uid, kind=item["kind"], href=href,
                                            content_hash=digest)
            record.kind, record.href, record.content_hash = item["kind"], href, digest
            record.etag, record.synced_at = etag, _utcnow()
            session.add(record)
            session.commit()
            summary["sent"] += 1
        for uid, record in stored.items():
            if uid not in wanted:
                client.delete(record.href)
                session.delete(record)
                session.commit()
                summary["deleted"] += 1
    except CalDavError as exc:
        session.rollback()
        account.last_error = str(exc)[:500]
        account.last_error_at = _utcnow()
        session.add(account)
        session.commit()
        raise
    account.last_sync_at = _utcnow()
    account.last_error = None
    account.last_error_at = None
    session.add(account)
    session.commit()
    return summary


def check_connection(account: CalendarAccount, *, timeout: int = 20, transport=None) -> str:
    calendars = Client(account, timeout=timeout, transport=transport).calendars()
    names = ", ".join(sorted(item["name"] for item in calendars)[:8])
    return f"Connexion réussie : {len(calendars)} agenda{s(len(calendars))} trouvé{s(len(calendars))}{' (' + names + ')' if names else ''}."


def forget_items(session: Session, account: CalendarAccount) -> None:
    for item in session.exec(select(CalendarItem).where(CalendarItem.account_id == account.id)).all():
        session.delete(item)
    session.commit()


# ---------------------------------------------------------------- background

_lock = threading.Lock()
_wake: threading.Event | None = None
_stop: threading.Event | None = None
_thread: threading.Thread | None = None


def sync_all(engine, timeout: int) -> dict:
    report = {"accounts": 0, "ok": 0, "failed": 0}
    with _lock, Session(engine) as session:
        for account in session.exec(select(CalendarAccount)).all():
            report["accounts"] += 1
            try:
                sync_account(session, account, timeout=timeout)
                report["ok"] += 1
            except CalDavError:
                report["failed"] += 1
            except Exception:  # never let one account stop the others
                logger.exception("calendar sync failed")
                session.rollback()
                report["failed"] += 1
    return report


def sync_user_now(session: Session, user_id: int, timeout: int) -> dict:
    account = get_account(session, user_id)
    if account is None:
        raise CalDavError("Configurez d’abord votre agenda Nextcloud.")
    with _lock:
        return sync_account(session, account, timeout=timeout)


def request_sync() -> None:
    """Something changed: synchronize in a few seconds (no-op when the
    background worker is not running, e.g. in tests)."""
    if _wake is not None:
        _wake.set()


def start_calendar_sync(engine, config) -> None:
    """Worker: runs a few seconds after a change, and every
    CALDAV_SYNC_INTERVAL_MIN minutes (to bring back the tasks ticked in
    Nextcloud and refresh the deadlines)."""
    global _wake, _stop, _thread
    if _thread is not None and _thread.is_alive():
        return
    interval = int(getattr(config, "caldav_sync_interval_min", 0) or 0)
    timeout = int(getattr(config, "caldav_timeout_sec", 20) or 20)
    _wake, _stop = threading.Event(), threading.Event()
    wake, stop = _wake, _stop

    def run() -> None:
        next_periodic = time.monotonic() + interval * 60 if interval else None
        while not stop.is_set():
            wait = None if next_periodic is None else max(1.0, next_periodic - time.monotonic())
            woke = wake.wait(wait)
            if stop.is_set():
                break
            if woke:
                time.sleep(DEBOUNCE_SECONDS)  # group the changes of one action
                wake.clear()
            try:
                sync_all(engine, timeout)
            except Exception:
                logger.exception("calendar sync failed")
            if next_periodic is not None and time.monotonic() >= next_periodic:
                next_periodic = time.monotonic() + interval * 60

    _thread = threading.Thread(target=run, name="calendar-sync", daemon=True)
    _thread.start()


def stop_calendar_sync() -> None:
    global _wake, _stop, _thread
    if _stop is not None:
        _stop.set()
    if _wake is not None:
        _wake.set()
    if _thread is not None:
        _thread.join(timeout=2)
    _wake = _stop = _thread = None
