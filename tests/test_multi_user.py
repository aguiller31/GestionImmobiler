"""Multi-user isolation, per-user mail/call settings, photo moves, timeline and
the global documents page."""
from app.db import MIGRATIONS

import io
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event
from sqlmodel import select

from app.db import get_session
from app.models import (
    ActivityLog,
    Contact,
    ContactKind,
    ContactPhone,
    ContactRole,
    Interaction,
    MailAccount,
    Photo,
)
from app.routes import contacts as contacts_routes, interactions as interactions_routes, web
from app.services import call_import, library, mail_imap, timeline
from app.services.activity import log_activity
from app.services.contact_points import format_phone_e164, normalize_phone
from app.services.contacts import (
    add_phone,
    contact_is_visible,
    create_contact,
    link_property,
    list_contacts_for_property,
    list_visible_contacts,
    update_phone,
)
from app.services.documents import list_user_documents, upload_document
from app.services.photos import delete_photo, move_photo_to_property, upload_photo
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _property(session, user, name):
    values = parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, Toulouse"}, user, session
    )
    return create_property(session, user.id, values)


def _jpeg(color="red"):
    content = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(content, format="JPEG")
    return content.getvalue()


def _client(session):
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.include_router(contacts_routes.router)
    test_app.include_router(interactions_routes.router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    return TestClient(test_app)


# ------------------------------------------------------------ private contacts


def test_contacts_are_owned_and_invisible_to_other_users(session):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    shared = _property(session, alice, "Partagé")
    from app.models import MemberRole, PropertyMember

    session.add(PropertyMember(user_id=bob.id, property_id=shared.id, role=MemberRole.VIEWER))
    session.commit()
    mine = create_contact(session, ContactKind.PERSON, "Plombier Alice", alice.id, phone="0611223344")
    theirs = create_contact(session, ContactKind.PERSON, "Plombier Bob", bob.id)
    link_property(session, mine.id, shared.id, ContactRole.SYNDIC)
    link_property(session, theirs.id, shared.id, ContactRole.SYNDIC)

    assert mine.user_id == alice.id
    assert [c.display_name for c in list_visible_contacts(session, alice.id)] == ["Plombier Alice"]
    assert contact_is_visible(session, mine.id, alice.id)
    assert not contact_is_visible(session, mine.id, bob.id)
    assert [c.id for c in list_contacts_for_property(session, shared.id, bob.id)] == [theirs.id]

    with _client(session) as client:
        client.cookies.set("current_user_id", str(bob.id))
        assert client.get(f"/contacts/{mine.id}").status_code == 404
        assert "Plombier Alice" not in client.get("/contacts").text


# -------------------------------------------------------------- phone numbers


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("06 12 34 56 78", "33612345678"),
        ("06-12-34-56-78", "33612345678"),
        ("06.12.34.56.78", "33612345678"),
        ("(06) 12 34 56 78", "33612345678"),
        ("+33 6 12 34 56 78", "33612345678"),
        ("+33 (0)6 12 34 56 78", "33612345678"),
        ("0033612345678", "33612345678"),
        ("612345678", "33612345678"),
        ("tel:+33612345678", "33612345678"),
        ("33612345678.0", "33612345678"),
        ("+44 20 7946 0958", "442079460958"),
    ],
)
def test_normalize_phone_accepts_common_spellings(raw, expected):
    assert normalize_phone(raw) == expected
    assert format_phone_e164(raw) == "+" + expected


def test_phone_edit_keeps_position_and_primary(session):
    user = create_user(session, "Alice")
    contact = create_contact(session, ContactKind.PERSON, "Martin", user.id, phone="0611111111")
    add_phone(session, contact.id, "0622222222")
    first = session.exec(
        select(ContactPhone).where(ContactPhone.contact_id == contact.id).order_by(ContactPhone.id)
    ).first()
    update_phone(session, contact.id, first.id, "07 33 33 33 33")
    rows = session.exec(
        select(ContactPhone).where(ContactPhone.contact_id == contact.id).order_by(ContactPhone.id)
    ).all()
    assert [row.phone_norm for row in rows] == ["33733333333", "33622222222"]


# --------------------------------------------------------------- call import


def test_call_csv_with_french_header_in_any_order(tmp_path):
    path = tmp_path / "appels.csv"
    path.write_text(
        "Durée;Numéro;Type;Date\n"
        "1 min 30;06.12.34.56.78;Entrant;03/12/2024 10:15\n"
        "00:45;+33 6 99 99 99 99;Sortant;2024-12-04 08:00:00\n",
        encoding="utf-8",
    )
    records = list(call_import.parse_call_file(path))
    assert [(r.phone_norm, r.direction, r.duration) for r in records] == [
        ("33612345678", "incoming", 90),
        ("33699999999", "outgoing", 45),
    ]


def test_call_directory_validation(tmp_path):
    data_dir, library_dir = tmp_path / "data", tmp_path / "data" / "library"
    library_dir.mkdir(parents=True)
    calls = tmp_path / "calls"
    calls.mkdir()
    assert call_import.validate_call_directory("", data_dir, library_dir) is None
    assert call_import.validate_call_directory(str(calls), data_dir, library_dir) == str(calls.resolve())
    for bad in ("relative/path", str(tmp_path / "missing"), str(data_dir), str(library_dir / "x"), "/"):
        with pytest.raises(ValueError):
            call_import.validate_call_directory(bad, data_dir, library_dir)


def test_call_ui_hidden_without_folder_and_shown_with_one(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = _property(session, user, "Bien")
    with _client(session) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get("/")
        assert 'href="/settings/calls"' not in page.text
        assert client.get("/settings/calls", follow_redirects=False).status_code == 303
        filters = client.get(f"/properties/{property_.id}/timeline").text
        assert "Appels" not in filters
        user.call_import_dir = str(tmp_path)
        session.add(user)
        session.commit()
        assert 'href="/settings/calls"' in client.get("/").text
        assert "Appels" in client.get(f"/properties/{property_.id}/timeline").text


def test_call_cannot_be_noted_while_call_features_are_hidden(session, tmp_path):
    """A call saved without a calls folder would never be shown: it is refused."""
    user = create_user(session, "Alice")
    contact = create_contact(session, ContactKind.PERSON, "Plombier", user.id)
    form = {"kind": "call", "direction": "outgoing", "summary": "Fuite", "occurred_at": "2026-05-12T09:30"}
    with _client(session) as client:
        client.cookies.set("current_user_id", str(user.id))
        refused = client.post(f"/contacts/{contact.id}/interactions", data=form)
        assert refused.status_code == 400
        assert "dossier des appels" in refused.text
        user.call_import_dir = str(tmp_path)
        session.add(user)
        session.commit()
        assert client.post(f"/contacts/{contact.id}/interactions", data=form).status_code == 200


# ---------------------------------------------------------------------- Gmail


def test_gmail_link_uses_message_id_search_for_the_right_account():
    url = mail_imap.gmail_message_url("<abc+1@mail.gmail.com>", "18a", "bob@gmail.com")
    assert url == "https://mail.google.com/mail/?authuser=bob%40gmail.com#search/rfc822msgid%3Aabc%2B1%40mail.gmail.com"
    assert mail_imap.gmail_message_url(None, "18a", None, 1) == "https://mail.google.com/mail/u/1/#all/18a"


def test_stored_app_password_wins_over_env(monkeypatch):
    monkeypatch.setenv("SOME_ENV_PW", "from-env")
    account = MailAccount(user_id=1, label="A", username="a@gmail.com", app_password="abcd efgh", password_env="SOME_ENV_PW")
    assert mail_imap.account_password(account) == "abcdefgh"
    account.app_password = None
    assert mail_imap.account_password(account) == "from-env"


class _OkIMAP:
    def login(self, user, password):
        return "OK", [b"ok"]

    def select(self, folder, readonly=False):
        assert readonly
        return "OK", [b"0"]

    def uid(self, command, *args):
        return "OK", [b""]

    def logout(self):
        pass


class _RejectingIMAP(_OkIMAP):
    def login(self, user, password):
        import imaplib

        raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")


def test_auto_sync_isolates_a_failing_account(session):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    for user in (alice, bob):
        create_contact(session, ContactKind.PERSON, f"Contact {user.name}", user.id, email=f"c-{user.id}@x.fr")
    bad = MailAccount(user_id=alice.id, label="Alice", username="alice@gmail.com", app_password="wrong")
    good = MailAccount(user_id=bob.id, label="Bob", username="bob@gmail.com", app_password="right")
    off = MailAccount(user_id=bob.id, label="Off", username="off@gmail.com", app_password="x", auto_sync=False)
    session.add_all([bad, good, off])
    session.commit()

    def factory(host, timeout):
        return _OkIMAP() if factory.calls.append(1) or len(factory.calls) > 1 else _RejectingIMAP()

    factory.calls = []
    report = mail_imap.sync_all_accounts(session, timeout=5, imap_factory=factory)
    assert report["accounts"] == 2 and report["failed"] == 1 and report["ok"] == 1
    session.refresh(bad)
    session.refresh(good)
    assert bad.last_error and bad.last_error_at is not None
    assert good.last_error is None and good.last_sync_at is not None


# --------------------------------------------------------------------- photos


def test_photo_move_to_other_property_and_delete(session, tmp_path):
    user = create_user(session, "Alice")
    source, target = _property(session, user, "Appart"), _property(session, user, "Parking")
    data_dir = tmp_path / "data"
    root = data_dir / "library"
    first, _ = upload_photo(session, source.id, user.id, "a.jpg", io.BytesIO(_jpeg("red")), data_dir, 10**6, room="kitchen", library_root=root)
    second, _ = upload_photo(session, source.id, user.id, "b.jpg", io.BytesIO(_jpeg("blue")), data_dir, 10**6, room="kitchen", library_root=root)
    assert first.is_cover

    moved = move_photo_to_property(session, first, target, room="other", library_root=root)
    assert moved.property_id == target.id and moved.is_cover
    assert library.resolve(moved.rel_path, root).is_file()
    assert moved.rel_path.startswith(f"{target.library_dir}/")
    session.refresh(second)
    assert second.is_cover  # source got a new cover

    delete_photo(session, second, data_dir, root)
    session.refresh(second)
    assert second.trashed_at is not None and not second.is_cover


# ------------------------------------------------------ timeline & documents


def test_property_timeline_merges_sources_with_constant_queries(session, database_engine):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    property_ = _property(session, alice, "Bien")
    contact = create_contact(session, ContactKind.PERSON, "Syndic", alice.id)
    other = create_contact(session, ContactKind.PERSON, "Privé Bob", bob.id)
    link_property(session, contact.id, property_.id, ContactRole.SYNDIC)
    from datetime import date, datetime

    from app.models import Event, EventKind

    for index in range(30):
        log_activity(session, property_.id, alice.id, "document_upload", f"Doc {index}", commit=False)
        session.add(Interaction(contact_id=contact.id, property_id=property_.id, kind="email",
                                direction="incoming", occurred_at=datetime(2024, 1, 1, 10, index),
                                subject=f"Mail {index}", source="manual"))
        session.add(Interaction(contact_id=contact.id, property_id=property_.id, kind="call",
                                direction="incoming", occurred_at=datetime(2024, 1, 2, 10, index), source="manual"))
    session.add(Interaction(contact_id=other.id, property_id=property_.id, kind="note",
                            occurred_at=datetime(2024, 1, 3), summary="secret", source="manual"))
    session.add(Event(property_id=property_.id, kind=EventKind.WORKS, date=date(2023, 6, 1), title="Toiture"))
    session.commit()

    timeline.property_timeline(session, property_.id, alice.id, include_calls=False)  # warm-up
    statements = []
    listener = lambda *args: statements.append(args[2])
    event.listen(database_engine, "before_cursor_execute", listener)
    try:
        result = timeline.property_timeline(session, property_.id, alice.id, include_calls=False, limit=20)
        count = len(statements)
        big = timeline.property_timeline(session, property_.id, alice.id, include_calls=False, limit=200)
        assert len(statements) - count == count
    finally:
        event.remove(database_engine, "before_cursor_execute", listener)
    assert count <= 4
    assert len(result["items"]) == 20 and result["has_more"]
    sources = {item["source"] for item in big["items"]}
    assert sources == {"activity", "email", "event"}  # no calls, no other user's note
    assert not any("secret" in (item["detail"] or "") for item in big["items"])
    assert big["items"][-1]["title"].endswith("Toiture") and big["items"][-1]["when"] == "01/06/2023"
    with_calls = timeline.property_timeline(session, property_.id, alice.id, include_calls=True, kind="call")
    assert {item["source"] for item in with_calls["items"]} == {"call"}


def test_global_documents_lists_only_member_properties(session, tmp_path):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    mine, theirs = _property(session, alice, "Appart"), _property(session, bob, "Autre")
    data_dir = tmp_path / "data"
    for property_, user, name in ((mine, alice, "bail.pdf"), (theirs, bob, "secret.pdf")):
        upload_document(session, property_.id, user.id, name, io.BytesIO(b"%PDF-1.4 " + name.encode()),
                        data_dir, 10**6, library_root=data_dir / "library")
    rows, total = list_user_documents(session, [mine.id])
    assert total == 1 and rows[0][1] == "Appart"
    with pytest.raises(ValueError):
        list_user_documents(session, [mine.id], property_id=theirs.id)
    with _client(session) as client:
        client.cookies.set("current_user_id", str(alice.id))
        page = client.get("/documents")
        assert page.status_code == 200
        assert "bail.pdf" in page.text and "secret.pdf" not in page.text
        assert client.get(f"/documents?property_id={theirs.id}").status_code == 400
        assert "bail.pdf" not in client.get("/documents?origin=email").text


# ------------------------------------------------------------------ migration


def test_migration_7_assigns_contact_owners_and_renormalizes_phones(tmp_path, monkeypatch):
    from sqlmodel import Session as DbSession

    from app.db import create_db_engine, initialize_database

    monkeypatch.setenv("CALL_IMPORT_DIR", "/srv/calls")
    engine = create_db_engine(str(tmp_path / "legacy.sqlite3"))
    initialize_database(engine)
    with DbSession(engine) as session:
        alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
        bobs_property = _property(session, bob, "Chez Bob")
        creator = create_contact(session, ContactKind.PERSON, "Créé par Bob", bob.id)
        linked = create_contact(session, ContactKind.PERSON, "Lié au bien de Bob", alice.id)
        orphan = create_contact(session, ContactKind.PERSON, "Orphelin", alice.id, phone="06 12 34 56 78")
        link_property(session, linked.id, bobs_property.id, ContactRole.SYNDIC)
        ids = (creator.id, linked.id, orphan.id, alice.id, bob.id)
    with engine.begin() as connection:  # simulate a version-6 database
        connection.exec_driver_sql("UPDATE contacts SET user_id = NULL")
        connection.exec_driver_sql(f"UPDATE contacts SET created_by = NULL WHERE id IN ({ids[1]}, {ids[2]})")
        connection.exec_driver_sql("UPDATE contact_phones SET phone_norm = '0612345678'")
        connection.exec_driver_sql("UPDATE users SET call_import_dir = NULL")
        connection.exec_driver_sql("PRAGMA user_version = 6")
    initialize_database(engine)
    initialize_database(engine)  # idempotent
    with engine.connect() as connection:
        owners = dict(connection.exec_driver_sql("SELECT id, user_id FROM contacts").all())
        norm = connection.exec_driver_sql("SELECT phone_norm FROM contact_phones").scalar_one()
        folder = connection.exec_driver_sql(f"SELECT call_import_dir FROM users WHERE id = {ids[3]}").scalar_one()
        version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
    engine.dispose()
    creator_id, linked_id, orphan_id, alice_id, bob_id = ids
    assert owners == {creator_id: bob_id, linked_id: bob_id, orphan_id: alice_id}
    assert norm == "33612345678"
    assert folder == "/srv/calls"
    assert version == MIGRATIONS[-1][0]


def test_tasker_file_with_comma_header_and_semicolon_rows_is_imported(session, tmp_path):
    """Regression: a "number,date,..." header followed by ";"-separated rows used
    to yield zero calls, so known contacts were never matched."""
    import os

    user = create_user(session, "Alice")
    contact = create_contact(
        session, ContactKind.PERSON, "Aurelia Tosi", user.id,
        email="atosi@example.com", phone="+33619941641",
    )
    folder = tmp_path / "calls"
    folder.mkdir()
    path = folder / "calls.csv"
    path.write_text(
        "number,date,duration,type,name\n"
        "0652619944;1796430238114;0;2;Antoine\n"
        "+33665441477;1796303724089;20;1;\n"
        "+33619941641;1796140316120;220;1;Aurélia Tosi\n",
        encoding="utf-8",
    )
    os.utime(path, (1_000_000_000, 1_000_000_000))  # settled
    assert len(list(call_import.parse_call_file(path))) == 3
    result = call_import.process_directory(
        session, folder, max_bytes=10**6, contact_ids=[contact.id], user_id=user.id,
        columns=("number", "date", "duration", "type", "name"),
    )
    assert result["new"] == 1 and result["unmatched"] == 2 and result["deleted"] == 1
    call = session.exec(select(Interaction).where(Interaction.contact_id == contact.id)).one()
    assert (call.kind, call.direction, call.duration_seconds) == ("call", "incoming", 220)


def test_gmail_address_turns_mailto_links_into_gmail_compose(session):
    from app.models import MailAccount
    from app.services.identity import gmail_address
    from app.services.users import create_user

    user = create_user(session, "Mail")
    assert gmail_address(user) is None
    session.add(MailAccount(user_id=user.id, label="Pro", imap_host="imap.exemple.fr", username="moi@exemple.fr"))
    session.commit()
    assert gmail_address(user) is None
    session.add(MailAccount(user_id=user.id, label="Gmail", imap_host="imap.gmail.com", username="moi@gmail.com"))
    session.commit()
    assert gmail_address(user) == "moi@gmail.com"
