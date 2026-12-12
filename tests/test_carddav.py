"""Contacts sent to the user's Nextcloud address book, against an in-memory CardDAV server."""

import base64
import re
from urllib.parse import unquote, urlsplit

import pytest
from sqlmodel import select

from app.models import CalendarAccount, Contact, ContactKind, ContactProperty, ContactRole
from app.services import calendar_sync, carddav
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user

BOOKS = "/remote.php/dav/addressbooks/users/alice/"


class FakeCardDav:
    def __init__(self, books=None):
        self.books = books if books is not None else {BOOKS + "contacts/": {"name": "Contacts", "cards": {}}}
        self.requests = []

    def __call__(self, method, url, headers, body, timeout, verify=True):
        path = unquote(urlsplit(url).path)
        self.requests.append((method, path))
        if headers.get("Authorization") != "Basic " + base64.b64encode(b"alice:secret").decode():
            return 401, {}, b""
        text = (body or b"").decode("utf-8")
        if method == "PROPFIND" and path == BOOKS:
            responses = "".join(
                f"<d:response><d:href>{href}</d:href><d:propstat><d:prop><d:displayname>{info['name']}</d:displayname>"
                "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype></d:prop>"
                "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>" for href, info in self.books.items())
            return 207, {}, ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                             'xmlns:card="urn:ietf:params:xml:ns:carddav">'
                             f"<d:response><d:href>{BOOKS}</d:href></d:response>{responses}</d:multistatus>").encode()
        if method == "MKCOL":
            self.books[path] = {"name": re.search(r"<d:displayname>(.*?)</d:displayname>", text).group(1), "cards": {}}
            return 201, {}, b""
        if method == "PUT":
            book = path.rsplit("/", 1)[0] + "/"
            if book not in self.books:
                return 404, {}, b""
            created = path not in self.books[book]["cards"]
            self.books[book]["cards"][path] = text
            return (201 if created else 204), {"ETag": '"1"'}, b""
        return 404, {}, b""


@pytest.fixture
def setup(session):
    user = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Taur, Toulouse"}, user, session)
    property_ = create_property(session, user.id, values)
    contact = Contact(kind=ContactKind.PERSON, display_name="Léa Petit", first_name="Léa", last_name="Petit",
                      email="lea@example.org", phone="06 12 34 56 78", address="3 place du Capitole; Toulouse",
                      notes="Préfère les SMS, le soir", user_id=user.id)
    session.add(contact)
    session.commit()
    session.add(ContactProperty(contact_id=contact.id, property_id=property_.id, role=ContactRole.TENANT))
    session.commit()
    return user, contact


def _account(session, user, **values):
    account = CalendarAccount(user_id=user.id, server_url="https://cloud.example.org", username="alice",
                              app_password="secret", **values)
    session.add(account)
    session.commit()
    return account


def test_contact_becomes_a_vcard_and_is_updated_not_duplicated(session, setup):
    user, contact = setup
    account = _account(session, user)
    server = FakeCardDav()
    message = carddav.send_contact(session, account, contact, transport=server)
    assert "ajouté" in message and "« Contacts »" in message
    cards = server.books[BOOKS + "contacts/"]["cards"]
    card = cards[f"{BOOKS}contacts/gestion-immobiliere-contact-{contact.id}.vcf"]
    assert card.startswith("BEGIN:VCARD\r\nVERSION:3.0\r\n") and card.endswith("END:VCARD\r\n")
    assert "FN:Léa Petit" in card and "N:Petit;Léa;;;" in card
    assert "EMAIL;TYPE=INTERNET,PREF:lea@example.org" in card and "TEL;TYPE=VOICE,PREF:06 12 34 56 78" in card
    assert "ADR;TYPE=HOME:;;3 place du Capitole\\; Toulouse;;;;" in card
    assert "NOTE:Locataire · Studio\\nPréfère les SMS\\, le soir" in card
    assert contact.carddav_sent_at is not None and account.contacts_href == BOOKS + "contacts/"
    # Sent again: the same card is replaced, the address book is not looked up again.
    contact.phone = "07 00 00 00 00"
    message = carddav.send_contact(session, account, contact, transport=server)
    assert "mis à jour" in message and len(cards) == 1
    assert "07 00 00 00 00" in next(iter(cards.values()))
    assert [method for method, _ in server.requests] == ["PROPFIND", "PUT", "PUT"]


def test_named_addressbook_is_created_and_no_account_means_no_sending(session, setup):
    user, contact = setup
    with pytest.raises(calendar_sync.CalDavError, match="Aucun compte Nextcloud"):
        carddav.send_contact(session, None, contact, transport=FakeCardDav())
    account = _account(session, user, contacts_addressbook="Locations")
    server = FakeCardDav()
    carddav.send_contact(session, account, contact, transport=server)
    assert server.books[BOOKS + "locations/"]["name"] == "Locations"
    assert account.contacts_href == BOOKS + "locations/"
    # Removed in Nextcloud: the error is shown and the address book is looked up again next time.
    del server.books[BOOKS + "locations/"]
    with pytest.raises(calendar_sync.CalDavError):
        carddav.send_contact(session, account, contact, transport=server)
    assert account.contacts_href is None
    # Organisation and escaping of special characters.
    org = Contact(kind=ContactKind.ORGANIZATION, display_name="Plomberie, Fils & Cie", user_id=user.id)
    card = carddav.vcard(org, [], [], [])
    assert "ORG:Plomberie\\, Fils & Cie" in card and "N:Plomberie\\, Fils & Cie;;;;" in card


def test_send_button_only_with_a_nextcloud_account(session, setup, client_for, monkeypatch):
    user, contact = setup
    client = client_for(user)
    page = client.get(f"/contacts/{contact.id}").text
    assert "Envoyer vers Nextcloud" in page and "disabled" in page and "Configurer Nextcloud" in page
    assert client.post(f"/contacts/{contact.id}/nextcloud").status_code == 400
    _account(session, user)
    server = FakeCardDav()
    monkeypatch.setattr(calendar_sync, "http_transport", server)
    response = client.post(f"/contacts/{contact.id}/nextcloud", follow_redirects=False)
    assert response.status_code == 303 and "nextcloud=" in response.headers["location"]
    page = client.get(response.headers["location"]).text
    assert "ajouté dans le carnet d’adresses Nextcloud" in page and "Mettre à jour dans Nextcloud" in page
    # Another user cannot send Alice's contact.
    bob = create_user(session, "Bob")
    assert client_for(bob).post(f"/contacts/{contact.id}/nextcloud").status_code == 404
    session.refresh(contact)
    assert session.exec(select(Contact)).first().carddav_sent_at is not None
