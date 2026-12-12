"""Send a contact to the user's Nextcloud address book (CardDAV).

Each user has at most one Nextcloud account (the one of « Nextcloud : agenda, tâches et contacts »,
services/calendar_sync.py): its server, identifier and app password are reused. Without that
account, nothing can be sent. The contact becomes a vCard 3.0 in the address book named in the
settings (« Contacts », Nextcloud's default, unless changed); the address book is created when it
does not exist. The card's UID comes from the contact, so sending again updates the same card
instead of making a duplicate. One way only: changes made in Nextcloud are not read back.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

from sqlmodel import Session, select

from app.models import CalendarAccount, Contact, ContactEmail, ContactPhone, ContactProperty, Property
from app.services.agenda import _fold
from app.services.calendar_sync import CalDavError, Client, _path, _xml, _xml_escape
from app.services.text import normalize

NS = {"d": "DAV:", "card": "urn:ietf:params:xml:ns:carddav"}
DEFAULT_BOOK = "Contacts"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def book_name(account: CalendarAccount) -> str:
    return (account.contacts_addressbook or "").strip() or DEFAULT_BOOK


def addressbook_home(client: Client) -> str:
    """https://cloud/remote.php/dav/addressbooks/users/<user>/ (next to the calendars)."""
    base = client.home.rsplit("/calendars/", 1)[0]
    return f"{base}/addressbooks/users/{quote(client.account.username, safe='')}/"


def addressbooks(client: Client) -> list[dict]:
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:propfind xmlns:d="DAV:"><d:prop><d:displayname/><d:resourcetype/></d:prop></d:propfind>'
    )
    try:
        _status, _headers, data = client.request(
            "PROPFIND", addressbook_home(client), body,
            {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}, ok=(207,),
        )
    except CalDavError as exc:
        if "code 404" in str(exc):
            raise CalDavError("Carnets d’adresses introuvables : vérifiez l’adresse de votre Nextcloud et "
                              "votre identifiant dans Mes réglages.") from exc
        raise
    result = []
    for response in _xml(data).findall("d:response", NS):
        href = response.findtext("d:href", default="", namespaces=NS)
        prop = response.find("d:propstat/d:prop", NS)
        if prop is None or prop.find("d:resourcetype/card:addressbook", NS) is None:
            continue
        slug = unquote(href.rstrip("/").rsplit("/", 1)[-1])
        name = prop.findtext("d:displayname", default="", namespaces=NS) or slug
        result.append({"href": href if href.endswith("/") else href + "/", "name": name, "slug": slug})
    return result


def _make_addressbook(client: Client, name: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", normalize(name)).strip("-") or "contacts"
    candidate, number = slug, 1
    while candidate in taken:
        number += 1
        candidate = f"{slug}-{number}"
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:mkcol xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav"><d:set><d:prop>'
        "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype>"
        f"<d:displayname>{_xml_escape(name)}</d:displayname>"
        "</d:prop></d:set></d:mkcol>"
    )
    url = f"{addressbook_home(client)}{candidate}/"
    client.request("MKCOL", url, body, {"Content-Type": "application/xml; charset=utf-8"}, ok=(201,))
    return urlsplit(url).path


def resolve_addressbook(client: Client, session: Session, account: CalendarAccount) -> str:
    """Path of the address book to write to, found by name (or by the end of its URL), else created."""
    if account.contacts_href:
        return account.contacts_href
    name = book_name(account)
    books = addressbooks(client)
    found = next((book for book in books if normalize(name) in (normalize(book["name"]), normalize(book["slug"]))), None)
    account.contacts_href = _path(found["href"]) if found else _make_addressbook(client, name, {b["slug"] for b in books})
    session.add(account)
    session.commit()
    return account.contacts_href


def _escape(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", ""))


def card_uid(contact: Contact) -> str:
    return f"gestion-immobiliere-contact-{contact.id}"


def vcard(contact: Contact, emails: list[str], phones: list[str], roles: list[str]) -> str:
    """vCard 3.0 of a contact (every e-mail and phone number, the address, the roles as a note)."""
    lines = ["BEGIN:VCARD", "VERSION:3.0", "PRODID:-//Gestion immobiliere//CardDAV//FR",
             f"UID:{card_uid(contact)}", f"FN:{_escape(contact.display_name)}"]
    if contact.kind.value == "organization":
        lines += [f"N:{_escape(contact.display_name)};;;;", f"ORG:{_escape(contact.display_name)}",
                  "X-ABShowAs:COMPANY"]
    else:
        last = contact.last_name or ("" if contact.first_name else contact.display_name)
        lines.append(f"N:{_escape(last)};{_escape(contact.first_name or '')};;;")
        if contact.organization_name:
            lines.append(f"ORG:{_escape(contact.organization_name)}")
    for index, email in enumerate(dict.fromkeys(item for item in [contact.email, *emails] if item)):
        lines.append(f"EMAIL;TYPE=INTERNET{',PREF' if index == 0 else ''}:{_escape(email)}")
    for index, phone in enumerate(dict.fromkeys(item for item in [contact.phone, *phones] if item)):
        lines.append(f"TEL;TYPE=VOICE{',PREF' if index == 0 else ''}:{_escape(phone)}")
    if contact.address:
        lines.append(f"ADR;TYPE=HOME:;;{_escape(contact.address)};;;;")
    note = "\n".join(part for part in ["\n".join(roles), contact.notes or ""] if part)
    if note:
        lines.append(f"NOTE:{_escape(note[:4000])}")
    lines += ["CATEGORIES:Gestion immobilière", f"REV:{_utcnow().strftime('%Y%m%dT%H%M%SZ')}", "END:VCARD"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def contact_card(session: Session, contact: Contact) -> str:
    from app.services.contact_roles import role_label  # noqa: PLC0415

    emails = [row.email for row in session.exec(select(ContactEmail).where(ContactEmail.contact_id == contact.id))]
    phones = [row.phone for row in session.exec(select(ContactPhone).where(ContactPhone.contact_id == contact.id))]
    roles = [f"{role_label(link)} · {property_.name}" for link, property_ in session.exec(
        select(ContactProperty, Property).join(Property, Property.id == ContactProperty.property_id)
        .where(ContactProperty.contact_id == contact.id))]
    return vcard(contact, emails, phones, roles)


def send_contact(session: Session, account: CalendarAccount | None, contact: Contact, *,
                 timeout: int = 20, transport=None) -> str:
    """Create or update the contact's card in Nextcloud; returns a message for the user."""
    if account is None or not account.app_password:
        raise CalDavError("Aucun compte Nextcloud n’est configuré : renseignez-le dans Mes réglages "
                          "(« Nextcloud : agenda, tâches et contacts »).")
    client = Client(account, timeout=timeout, transport=transport)
    book = resolve_addressbook(client, session, account)
    href = f"{book.rstrip('/')}/{card_uid(contact)}.vcf"
    try:
        client.request("PUT", client.url(href), contact_card(session, contact),
                       {"Content-Type": "text/vcard; charset=utf-8"}, ok=(200, 201, 204))
    except CalDavError as exc:
        if "code 404" in str(exc) or "code 409" in str(exc):  # the address book was removed
            account.contacts_href = None
            session.add(account)
            session.commit()
        raise
    updated = contact.carddav_sent_at is not None
    contact.carddav_sent_at = _utcnow()
    session.add(contact)
    session.commit()
    verb = "mis à jour" if updated else "ajouté"
    return f"{contact.display_name} {verb} dans le carnet d’adresses Nextcloud « {book_name(account)} »."
