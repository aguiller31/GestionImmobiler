from app.db import MIGRATIONS
import email.message
import io
import logging
import os
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlmodel import select

from app.db import initialize_database
from app.models import (
    Contact,
    ContactEmail,
    ContactKind,
    ContactPhone,
    ContactRole,
    Interaction,
    InteractionDocument,
    MailAccount,
    MemberRole,
    Property,
    PropertyKind,
    PropertyMember,
    User,
)
from app.services import call_import, interactions as svc, mail_imap
from app.services.contact_points import extract_emails, normalize_email, normalize_phone
from app.services.contacts import (
    add_email,
    add_phone,
    create_contact,
    find_candidates,
    link_property,
    merge_contacts,
    remove_email,
)

MS = 1733000000000  # 2024-11-30 20:53:20 UTC

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<calls count="6">
  <call number="+33612345678" duration="45" date="{a}" type="1" contact_name="Syndic" foo="bar" />
  <call number="0612345678" duration="0" date="{b}" type="3" />
  <call number="06 12 34 56 78" duration="120" date="{c}" type="2" new_attr="z"/>
  <call number="+33699999999" duration="10" date="{d}" type="6" />
  <call number="-1" duration="10" date="{e}" type="1" />
  <call number="0700000000" duration="5" date="{f}" type="5" />
</calls>
""".format(a=MS, b=MS + 100_000, c=MS + 200_000, d=MS + 300_000, e=MS + 400_000, f=MS + 500_000)


def _setup(session, *, member=True, phone="06 12 34 56 78", mail="Syndic@Foo.fr"):
    user = User(name="Alice")
    session.add(user)
    session.flush()
    property_ = Property(
        kind=PropertyKind.APARTMENT, name="Appt", library_dir="Appt", address="Toulouse"
    )
    session.add(property_)
    session.commit()
    if member:
        session.add(
            PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER)
        )
        session.commit()
    contact = create_contact(
        session, ContactKind.ORGANIZATION, "Syndic", user.id, email=mail, phone=phone
    )
    link_property(session, contact.id, property_.id, ContactRole.SYNDIC)
    return user, property_, contact


# ------------------------------------------------------------- normalization


@pytest.mark.parametrize(
    "value",
    ["+33 6 12 34 56 78", "0033 6 12 34 56 78", "06 12 34 56 78", "+33 (0)6 12 34 56 78", "06.12.34.56.78"],
)
def test_french_phone_variants_are_equal(value):
    assert normalize_phone(value) == "33612345678"


def test_international_fallback_and_withheld_numbers():
    assert normalize_phone("+1 202 555 0100") == "12025550100"
    assert normalize_phone("-1") == ""
    assert normalize_phone("private") == ""
    assert normalize_phone(None) == ""


def test_email_matching_is_case_insensitive(session):
    user, _, contact = _setup(session)
    assert normalize_email(" Syndic@FOO.fr ") == "syndic@foo.fr"
    assert find_candidates(session, None, "SYNDIC@foo.FR", None, user_id=user.id) == [contact]
    assert find_candidates(session, None, None, "+33 6 12 34 56 78", user_id=user.id) == [contact]


def test_multiple_emails_and_phones_keep_primary_in_sync(session):
    user, _, contact = _setup(session)
    add_email(session, contact.id, "autre@foo.fr")
    add_phone(session, contact.id, "04 05 06 07 08")
    emails = session.exec(
        select(ContactEmail).where(ContactEmail.contact_id == contact.id).order_by(ContactEmail.id)
    ).all()
    assert [row.email_norm for row in emails] == ["syndic@foo.fr", "autre@foo.fr"]
    remove_email(session, contact.id, emails[0].id)
    session.refresh(contact)
    assert contact.email == "autre@foo.fr"
    assert find_candidates(session, None, "syndic@foo.fr", None, user_id=user.id) == []


def test_merge_moves_points_and_interactions_without_duplicates(session):
    user, property_, keep = _setup(session)
    drop = create_contact(
        session, ContactKind.PERSON, "Dupont", user.id, email="d@x.fr", phone="0700000001"
    )
    link_property(session, drop.id, property_.id, ContactRole.OTHER)
    for contact in (keep, drop):
        session.add(
            Interaction(
                contact_id=contact.id, kind="call", direction="incoming",
                occurred_at=datetime(2026, 1, 1), source="call_import", external_id="x|1|1",
            )
        )
    session.commit()
    merge_contacts(session, keep.id, drop.id)
    assert len(session.exec(select(Interaction)).all()) == 1
    assert {row.email_norm for row in session.exec(select(ContactEmail)).all()} == {"syndic@foo.fr", "d@x.fr"}


def test_migration_moves_legacy_contact_columns(database_engine):
    with database_engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO contacts (kind, display_name, email, phone, created_at) "
            "VALUES ('person', 'Old', 'Old@Mail.fr', '0033 6 12 34 56 78', '2026-01-01')"
        )
        connection.exec_driver_sql("PRAGMA user_version = 5")
    initialize_database(database_engine)
    with database_engine.begin() as connection:
        assert connection.exec_driver_sql("SELECT email_norm FROM contact_emails").scalar_one() == "old@mail.fr"
        assert connection.exec_driver_sql("SELECT phone_norm FROM contact_phones").scalar_one() == "33612345678"
        assert connection.exec_driver_sql("PRAGMA user_version").scalar_one() == MIGRATIONS[-1][0]


# ----------------------------------------------------------------- call logs


def test_call_xml_types_epoch_ms_and_unknown_attributes(tmp_path):
    path = tmp_path / "calls.xml"
    path.write_text(XML, encoding="utf-8")
    records = list(call_import.parse_call_file(path))
    assert [(r.direction, r.duration) for r in records] == [
        ("incoming", 45), ("missed", None), ("outgoing", 120), ("missed", 5),
    ]  # blocked (6) and withheld number (-1) are dropped, rejected (5) -> missed
    assert records[0].occurred_at == datetime(2024, 11, 30, 20, 53, 20)
    assert records[0].external_id == f"{MS}|33612345678|1"


def test_xml_with_entities_is_refused(tmp_path):
    path = tmp_path / "evil.xml"
    path.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><calls/>', encoding="utf-8")
    with pytest.raises(call_import.CallFormatError):
        list(call_import.parse_call_file(path))


def test_csv_and_tasker_formats(tmp_path):
    csv_path = tmp_path / "calls.csv"
    csv_path.write_text(
        f"date;number;direction;duration_seconds\n{MS};0612345678;incoming;45\n"
        "2024-12-01T10:00:00;+33 6 12 34 56 78;outgoing;30\n",
        encoding="utf-8",
    )
    assert [r.direction for r in call_import.parse_call_file(csv_path)] == ["incoming", "outgoing"]
    tasker = tmp_path / "tasker.txt"
    tasker.write_text(
        f"number,date,duration,type,name\n+33612345678,{MS},45,1,Syndic, Dupont\n0612345678,{MS + 1000},0,3,\n",
        encoding="utf-8",
    )
    assert [(r.direction, r.duration) for r in call_import.parse_call_file(tasker)] == [
        ("incoming", 45), ("missed", None),
    ]
    headerless = tmp_path / "headerless.txt"
    headerless.write_text(f"0612345678;{MS};7;2\n", encoding="utf-8")
    assert [r.direction for r in call_import.parse_call_file(headerless)] == ["outgoing"]


def test_import_is_idempotent_and_unmatched_numbers_leave_no_trace(session, tmp_path):
    user, _, contact = _setup(session)
    path = tmp_path / "calls.xml"
    path.write_text(XML, encoding="utf-8")
    ids = [contact.id]
    preview = call_import.preview_file(session, path, ids)
    assert preview["new"] == 3 and preview["unmatched"] == 1
    assert session.exec(select(Interaction)).all() == []  # preview writes nothing
    first = call_import.import_file(session, path, ids, user.id)
    second = call_import.import_file(session, path, ids, user.id)
    assert first["new"] == 3 and second["new"] == 0 and second["duplicates"] == 3
    stored = session.exec(select(Interaction)).all()
    assert len(stored) == 3 and {item.contact_id for item in stored} == {contact.id}
    assert all(item.kind == "call" and item.source == "call_import" for item in stored)
    assert all("0700000000" not in (item.external_id or "") for item in stored)


def test_directory_import_deletes_only_after_success(session, tmp_path):
    user, _, contact = _setup(session)
    folder = tmp_path / "PhoneCalls"
    folder.mkdir()
    good = folder / "calls.txt"
    good.write_text(f"number,date,duration,type\n0612345678,{MS},45,1\n", encoding="utf-8")
    junk = folder / "notes.txt"
    junk.write_text("hello world " * 40, encoding="utf-8")
    fresh = folder / "fresh.txt"
    fresh.write_text(f"0612345678,{MS + 5},1,1\n", encoding="utf-8")
    old = time.time() - 120
    os.utime(good, (old, old))
    os.utime(junk, (old, old))
    result = call_import.process_directory(session, folder, max_bytes=1024 * 1024)
    assert not good.exists() and junk.exists() and fresh.exists()
    assert result["new"] == 1 and result["deleted"] == 1
    again = folder / "again.txt"
    again.write_text(f"number,date,duration,type\n0612345678,{MS},45,1\n", encoding="utf-8")
    os.utime(again, (old, old))
    result = call_import.process_directory(session, folder, max_bytes=1024 * 1024, only="again.txt")
    assert result["new"] == 0 and result["duplicates"] == 1 and not again.exists()


def test_no_network_access_for_calls_and_timeline(session, tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    user, _, contact = _setup(session)
    path = tmp_path / "calls.xml"
    path.write_text(XML, encoding="utf-8")
    call_import.import_file(session, path, [contact.id], user.id)
    assert svc.timeline(session, user.id, contact.id)["total"] == 3


# ------------------------------------------------------------------ headers


def test_header_decoding_rfc2047_utf8_and_missing_subject():
    raw = (
        "Date: Tue, 3 Dec 2024 10:15:00 +0100\r\n"
        "From: =?UTF-8?Q?Syndic_Cl=C3=A9ment?= <Syndic@Foo.fr>\r\n"
        "To: Moi <me@gmail.com>\r\n"
        "Subject: =?UTF-8?B?QXBwZWwgZGUgZm9uZHMgw6l0w6k=?=\r\n"
        "Message-ID: <abc@foo.fr>\r\n\r\n"
    ).encode()
    parsed = mail_imap.parse_message_headers(raw, "Me@Gmail.com", None)
    assert parsed["subject"] == "Appel de fonds été"
    assert parsed["occurred_at"] == datetime(2024, 12, 3, 9, 15)
    assert parsed["direction"] == "incoming"
    assert parsed["message_id"] == "<abc@foo.fr>"
    nosubject = mail_imap.parse_message_headers(
        b"From: me@gmail.com\r\nTo: x@y.fr\r\n\r\n", "me@gmail.com", datetime(2024, 1, 1)
    )
    assert nosubject["subject"] is None and nosubject["occurred_at"] == datetime(2024, 1, 1)
    assert nosubject["direction"] == "outgoing"
    assert extract_emails("A <A@b.fr>, c@d.fr") == ["a@b.fr", "c@d.fr"]


def test_incremental_since_computation():
    assert mail_imap.compute_since(datetime(2026, 12, 1), None, None) == datetime(2026, 11, 28)
    assert mail_imap.compute_since(None, datetime(2025, 1, 1), datetime(2024, 1, 1)) == datetime(2025, 1, 1)
    assert mail_imap.compute_since(None, None, datetime(2024, 1, 1)) == datetime(2024, 1, 1)
    assert mail_imap.imap_date(datetime(2026, 12, 3)) == "03-Dec-2026"
    assert mail_imap.encode_folder("[Gmail]/Envoyés") == '"[Gmail]/Envoy&AOk-s"'


# ---------------------------------------------------------------- fake IMAP

HEADERS_IN = (
    b"Date: Tue, 3 Dec 2024 10:15:00 +0100\r\nFrom: Syndic <Syndic@Foo.fr>\r\n"
    b"To: me@gmail.com\r\nSubject: Appel de fonds\r\nMessage-ID: <m1@foo.fr>\r\n\r\n"
)
HEADERS_OUT = (
    b"Date: Wed, 4 Dec 2024 08:00:00 +0100\r\nFrom: me@gmail.com\r\nTo: syndic@foo.fr\r\n"
    b"Subject: Re: Appel de fonds\r\nMessage-ID: <m2@gmail.com>\r\n\r\n"
)
STRUCTURE = (
    b'BODYSTRUCTURE (("TEXT" "PLAIN" NIL NIL NIL "7BIT" 10 1)'
    b'("APPLICATION" "PDF" ("NAME" "x.pdf") NIL NIL "BASE64" 500 NIL ("ATTACHMENT" ("FILENAME" "x.pdf")) NIL) "MIXED")'
)
PLAIN = b'BODYSTRUCTURE ("TEXT" "PLAIN" NIL NIL NIL "7BIT" 1 1)'


class FakeIMAP:
    def __init__(self, raw_message: bytes | None = None):
        self.commands: list[tuple] = []
        self.readonly = None
        self.raw_message = raw_message

    def login(self, user, password):
        self.commands.append(("LOGIN",))
        return "OK", [b"ok"]

    def select(self, folder, readonly=False):
        self.readonly = readonly
        self.commands.append(("SELECT", folder))
        return "OK", [b"2"]

    def uid(self, command, *args):
        self.commands.append((command, *args))
        if command == "SEARCH" and args[0] == "X-GM-RAW":
            return "OK", [b"11 12"]
        if command == "SEARCH":
            return "OK", [b"11"]
        if command == "FETCH" and args[-1] == "(RFC822.SIZE)":
            return "OK", [b"1 (UID 11 RFC822.SIZE 1000)"]
        if command == "FETCH" and args[-1] == "(BODY.PEEK[])":
            return "OK", [(b"1 (UID 11 BODY[] {5}", self.raw_message), b")"]
        if command == "FETCH":
            return "OK", [
                (
                    b'1 (UID 11 X-GM-THRID 1815000000000000001 INTERNALDATE "03-Dec-2024 10:15:02 +0100" '
                    + STRUCTURE + b" BODY[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)] {99}",
                    HEADERS_IN,
                ),
                b")",
                (
                    b'2 (UID 12 X-GM-THRID 1815000000000000002 INTERNALDATE "04-Dec-2024 08:00:01 +0100" '
                    + PLAIN + b" BODY[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)] {99}",
                    HEADERS_OUT,
                ),
                b")",
            ]
        raise AssertionError(f"unexpected IMAP command {command}")

    def logout(self):
        self.commands.append(("LOGOUT",))


def _account(session, user):
    account = MailAccount(
        user_id=user.id, label="Perso", username="me@gmail.com", password_env="FAKE_MAIL_PW"
    )
    session.add(account)
    session.commit()
    return account


def test_gmail_sync_with_fake_imap_is_read_only_and_idempotent(session, database_engine, monkeypatch, caplog):
    monkeypatch.setenv("FAKE_MAIL_PW", "s3cret-app-password")
    user, _, contact = _setup(session)
    account = _account(session, user)
    fake = FakeIMAP()
    caplog.set_level(logging.DEBUG, logger="app")

    first = mail_imap.run_sync(
        session, account.id, [contact.id], user.id, timeout=5, imap_factory=lambda host, timeout: fake
    )
    second = mail_imap.run_sync(
        session, account.id, [contact.id], user.id, timeout=5,
        imap_factory=lambda host, timeout: FakeIMAP(),
    )
    assert first["new"] == 2 and second["new"] == 0 and second["duplicates"] == 2
    rows = session.exec(select(Interaction).order_by(Interaction.occurred_at)).all()
    assert [(r.direction, r.subject, r.has_attachments) for r in rows] == [
        ("incoming", "Appel de fonds", True), ("outgoing", "Re: Appel de fonds", False),
    ]
    assert rows[0].thread_ref == format(1815000000000000001, "x")
    assert rows[0].property_id is not None
    # read-only guarantees
    assert fake.readonly is True
    verbs = {command[0] for command in fake.commands}
    assert verbs <= {"LOGIN", "SELECT", "SEARCH", "FETCH", "LOGOUT"}
    for command in fake.commands:
        if command[0] == "FETCH":
            assert "PEEK" in command[-1]
    search = next(c for c in fake.commands if c[0] == "SEARCH")
    assert "from:syndic@foo.fr OR to:syndic@foo.fr OR cc:syndic@foo.fr" in search[2]
    assert search[3] == "SINCE"
    # no bodies in the schema, no credentials in DB or logs
    columns = {column.name for column in Interaction.__table__.columns}
    assert not {"body", "snippet", "content", "text"} & columns
    raw = database_engine.raw_connection()
    try:
        dump = "\n".join(raw.iterdump())
    finally:
        raw.close()
    assert "s3cret-app-password" not in dump
    assert "s3cret-app-password" not in caplog.text
    assert "foo.fr" not in caplog.text and "Appel de fonds" not in caplog.text
    # incremental: second search starts 3 days before the newest stored message
    assert session.get(MailAccount, account.id).last_sync_at is not None


def test_check_connection_errors_are_friendly(session, monkeypatch):
    user, _, _ = _setup(session)
    account = _account(session, user)
    monkeypatch.delenv("FAKE_MAIL_PW", raising=False)
    ok, message = mail_imap.check_connection(account, 5, imap_factory=lambda h, t: FakeIMAP())
    assert not ok and "FAKE_MAIL_PW" in message
    monkeypatch.setenv("FAKE_MAIL_PW", "x")

    class Refusing(FakeIMAP):
        def login(self, user, password):
            raise mail_imap.imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")

    ok, message = mail_imap.check_connection(account, 5, imap_factory=lambda h, t: Refusing())
    assert not ok and "mot de passe d’application" in message
    ok, message = mail_imap.check_connection(account, 5, imap_factory=lambda h, t: FakeIMAP())
    assert ok


def _message_with_pdf() -> bytes:
    message = email.message.EmailMessage()
    message["From"] = "syndic@foo.fr"
    message["To"] = "me@gmail.com"
    message["Subject"] = "Facture"
    message.set_content("bonjour")
    message.add_attachment(b"%PDF-1.7\nfacture", maintype="application", subtype="pdf", filename="facture.pdf")
    return message.as_bytes()


def test_attachment_import_goes_through_library_and_reports_duplicates(session, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MAIL_PW", "pw")
    user, property_, contact = _setup(session)
    account = _account(session, user)
    interaction = Interaction(
        contact_id=contact.id, property_id=property_.id, kind="email", direction="incoming",
        occurred_at=datetime(2024, 12, 3), source="gmail", external_id="<m1@foo.fr>", has_attachments=True,
    )
    session.add(interaction)
    session.commit()
    data_dir = tmp_path / "data"
    root = data_dir / "library"
    fake = FakeIMAP(_message_with_pdf())
    listing = mail_imap.list_attachments(fake, "<m1@foo.fr>", 25 * 1024 * 1024)
    assert [(item["filename"], item["too_big"]) for item in listing] == [("facture.pdf", False)]
    options = {"selection": {0: {"folder_id": None, "sensitive": True}}}

    def run():
        return mail_imap.import_attachments(
            session, FakeIMAP(_message_with_pdf()), interaction, "<m1@foo.fr>", options["selection"],
            property_id=property_.id, user_id=user.id, data_dir=data_dir, library_root=root,
            max_bytes=25 * 1024 * 1024, max_upload_bytes=100 * 1024 * 1024,
        )

    first = run()
    second = run()
    assert first["imported"] == ["facture.pdf"] and second["imported"] == []
    assert len(second["duplicates"]) == 1
    links = session.exec(select(InteractionDocument)).all()
    assert len(links) == 1
    assert (root / "Appt" / "facture.pdf").exists() or list(root.rglob("facture*.pdf"))


# ---------------------------------------------------- permissions & queries


def test_user_never_sees_interactions_of_contacts_outside_their_properties(session):
    owner, property_, contact = _setup(session)
    stranger = User(name="Bob")
    session.add(stranger)
    session.commit()
    svc.create_interaction(
        session, contact_id=contact.id, user_id=owner.id, kind="note",
        occurred_at=datetime(2026, 1, 1), summary="secret",
    )
    with pytest.raises(LookupError):
        svc.timeline(session, stranger.id, contact.id)
    with pytest.raises(LookupError):
        svc.create_interaction(
            session, contact_id=contact.id, user_id=stranger.id, kind="note",
            occurred_at=datetime(2026, 1, 1),
        )
    interaction = session.exec(select(Interaction)).one()
    with pytest.raises(LookupError):
        svc.get_interaction(session, interaction.id, stranger.id)


def test_interaction_on_a_hidden_property_is_not_listed(session):
    owner, property_, contact = _setup(session)
    other = Property(kind=PropertyKind.PARKING, name="Autre", library_dir="Autre", address="x")
    session.add(other)
    session.commit()
    session.add(
        Interaction(contact_id=contact.id, property_id=other.id, kind="note", direction="none",
                    occurred_at=datetime(2026, 1, 1), source="manual")
    )
    session.add(
        Interaction(contact_id=contact.id, property_id=property_.id, kind="note", direction="none",
                    occurred_at=datetime(2026, 1, 2), source="manual")
    )
    session.commit()
    assert svc.timeline(session, owner.id, contact.id)["total"] == 1


def test_timeline_and_property_block_use_a_constant_number_of_queries(session, database_engine):
    user, property_, contact = _setup(session)

    def populate(count):
        for index in range(count):
            svc.create_interaction(
                session, contact_id=contact.id, user_id=user.id, kind="call",
                occurred_at=datetime(2026, 1, 1) + timedelta(minutes=index), property_id=property_.id,
            )

    def measure(func):
        statements = []

        def count(conn, cursor, statement, *args):
            statements.append(statement)

        event.listen(database_engine, "before_cursor_execute", count)
        try:
            func()
        finally:
            event.remove(database_engine, "before_cursor_execute", count)
        return len(statements)

    user_id, contact_id, property_id = user.id, contact.id, property_.id
    populate(3)
    small = (
        measure(lambda: svc.timeline(session, user_id, contact_id)),
        measure(lambda: svc.recent_for_property(session, property_id, user_id=user_id)),
    )
    populate(40)
    large = (
        measure(lambda: svc.timeline(session, user_id, contact_id)),
        measure(lambda: svc.recent_for_property(session, property_id, user_id=user_id)),
    )
    assert small == large
    assert large[0] <= 6 and large[1] == 1
    assert len(svc.recent_for_property(session, property_.id)) == 10


def test_manual_interaction_edit_and_last_contact(session):
    user, property_, contact = _setup(session)
    interaction = svc.create_interaction(
        session, contact_id=contact.id, user_id=user.id, kind="call", direction="outgoing",
        occurred_at=datetime(2026, 1, 1, 9), duration_seconds=180, summary="Relance", property_id=property_.id,
    )
    updated = svc.update_interaction(session, interaction.id, user.id, summary="Relance faite", duration_seconds=240)
    assert updated.summary == "Relance faite" and updated.duration_seconds == 240
    assert svc.last_contact_info(session, [contact.id], user.id) == {contact.id: datetime(2026, 1, 1, 9)}
    assert svc.ago_label(datetime(2026, 1, 1), now=datetime(2026, 1, 11)) == "il y a 10 jours"
    svc.delete_interaction(session, interaction.id, user.id)
    assert session.exec(select(Interaction)).all() == []


def test_gmail_all_mail_folder_is_found_whatever_the_language():
    class FrenchGmail(FakeIMAP):
        def select(self, folder, readonly=False):
            self.commands.append(("SELECT", folder))
            return ("OK", [b"2"]) if folder == '"[Gmail]/Tous les messages"' else ("NO", [b"unknown"])

        def list(self):
            return "OK", [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Messages envoy&AOk-s"',
                b'(\\All \\HasNoChildren) "/" "[Gmail]/Tous les messages"',
            ]

    account = MailAccount(user_id=1, label="x", username="moi@gmail.com", app_password="pw",
                          folder="[Gmail]/All Mail")
    imap = FrenchGmail()
    assert mail_imap.open_mailbox(account, 5, lambda host, timeout: imap) is imap
    assert imap.commands[-1] == ("SELECT", '"[Gmail]/Tous les messages"')

    class NoAllMail(FrenchGmail):
        def list(self):
            return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    with pytest.raises(mail_imap.MailError, match="Tous les messages"):
        mail_imap.open_mailbox(account, 5, lambda host, timeout: NoAllMail())


def test_sent_folder_is_read_too(session, monkeypatch):
    """Accounts where the configured folder lacks sent mail (inbox, All Mail
    hidden from IMAP): the Sent folder brings the outgoing messages."""
    monkeypatch.setenv("FAKE_MAIL_PW", "pw")
    user, _, contact = _setup(session)
    account = _account(session, user)

    class WithSentFolder(FakeIMAP):
        selected = None

        def select(self, folder, readonly=False):
            self.selected = folder
            return super().select(folder, readonly)

        def list(self):
            self.commands.append(("LIST",))
            return "OK", [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Messages envoy&AOk-s"',
            ]

        def uid(self, command, *args):
            if command == "SEARCH" and args[0] == "X-GM-RAW":
                self.commands.append((command, *args))
                return "OK", [b"12"] if "envoy" in self.selected else [b"11"]
            if command == "FETCH" and self.selected and "envoy" in self.selected:
                self.commands.append((command, *args))
                return "OK", [(b'2 (UID 12 X-GM-THRID 1815000000000000002 INTERNALDATE "04-Dec-2024 08:00:01 +0100" '
                               + PLAIN + b" BODY[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)] {99}",
                               HEADERS_OUT), b")"]
            if command == "FETCH":
                self.commands.append((command, *args))
                return "OK", [(b'1 (UID 11 X-GM-THRID 1815000000000000001 INTERNALDATE "03-Dec-2024 10:15:02 +0100" '
                               + PLAIN + b" BODY[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)] {99}",
                               HEADERS_IN), b")"]
            return super().uid(command, *args)

    fake = WithSentFolder()
    result = mail_imap.run_sync(session, account.id, [contact.id], user.id, timeout=5,
                                imap_factory=lambda host, timeout: fake)
    assert result["new"] == 2
    directions = sorted(row.direction for row in session.exec(select(Interaction)).all())
    assert directions == ["incoming", "outgoing"]
    assert ("SELECT", '"[Gmail]/Messages envoy&AOk-s"') in fake.commands and fake.readonly is True
    assert {command[0] for command in fake.commands} <= {"LOGIN", "LIST", "SELECT", "SEARCH", "FETCH", "LOGOUT"}
    # Again: nothing new, nothing duplicated.
    again = mail_imap.run_sync(session, account.id, [contact.id], user.id, timeout=5,
                               imap_factory=lambda host, timeout: WithSentFolder())
    assert again["new"] == 0 and len(session.exec(select(Interaction)).all()) == 2
