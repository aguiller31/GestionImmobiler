"""« Mes comptes bancaires »: IBANs and RIB documents per user, given in the e-mails asking for a
payment (fictitious accounts: the IBANs are the standard examples of the banks' documentation)."""

from datetime import date

import pytest
from sqlmodel import select

from app.models import BankAccount, MailAccount
from app.services import bank_accounts, candidates, rent_mail
from app.services import letters as letters_svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user

IBAN = "FR7630006000011234567890189"
OTHER_IBAN = "DE89370400440532013000"
PDF = b"%PDF-1.4\n% RIB fictif\n%%EOF"


@pytest.fixture
def owner(session):
    user = create_user(session, "Bailleur Fictif")
    user.first_name, user.last_name = "Paul", "Fictif"
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def drafts(monkeypatch):
    from app.services import mailer

    sent = []

    def fake(session_, user, to, subject, body, attachments=(), **_):
        sent.append({"to": to, "subject": subject, "body": body, "attachments": list(attachments)})
        return "https://mail.google.com/mail/u/0/#drafts"

    monkeypatch.setattr(mailer, "save_draft_as_user", fake)
    return sent


def _rib_menu(page: str) -> str:
    start = page.index('name="rib"')
    return page[start:page.index("</select>", start)]


def _add(client, **fields):
    data = {"label": "Compte loyers", "holder": "Paul Fictif", "iban": "fr76 3000 6000 0112 3456 7890 189",
            "bic": "agri fr pp xxx", "bank": "Banque Fictive", **fields}
    files = {"doc": ("rib-banque.pdf", PDF, "application/pdf")} if "nodoc" not in fields else None
    data.pop("nodoc", None)
    return client.post("/settings/bank-accounts", data=data, files=files, follow_redirects=False)


def test_iban_check_and_formatting():
    assert bank_accounts.valid_iban(IBAN) and bank_accounts.valid_iban(OTHER_IBAN)
    assert not bank_accounts.valid_iban("FR7630006000011234567890188")  # wrong key
    assert not bank_accounts.valid_iban("FR76")
    assert bank_accounts.clean_iban(" fr76 3000-6000 ") == "FR7630006000"
    assert bank_accounts.spaced(IBAN) == "FR76 3000 6000 0112 3456 7890 189"
    assert bank_accounts.masked(IBAN) == "FR76 •••• 0189"


def test_several_accounts_per_user_with_their_rib(session, owner, client_for):
    client = client_for(owner)
    response = _add(client)
    assert response.headers["location"].endswith("bank=saved#comptes")
    first = session.exec(select(BankAccount)).one()
    assert first.iban == IBAN and first.bic == "AGRIFRPPXXX" and first.is_default  # the first one is the default
    assert first.doc == PDF and first.doc_name == "rib-banque.pdf" and first.doc_mime == "application/pdf"
    _add(client, label="Compte SCI", iban=OTHER_IBAN, bic="", nodoc="1", is_default="1")
    accounts = bank_accounts.accounts(session, owner.id)
    assert [account.label for account in accounts] == ["Compte SCI", "Compte loyers"]
    assert [account.is_default for account in accounts] == [True, False]

    page = client.get("/settings/account").text
    # The BIC is typed in groups (« AGRI FR PP XXX »): the field leaves room for the spaces.
    bic_field = page[page.index('name="bic"'):]
    assert int(bic_field.split('maxlength="')[1].split('"')[0]) >= len("AGRI FR PP XXX")
    assert 'id="comptes"' in page and "FR76 3000 6000 0112 3456 7890 189" in page and "sans RIB joint" in page
    rib = client.get(f"/settings/bank-accounts/{first.id}/rib")
    assert rib.status_code == 200 and rib.content == PDF and rib.headers["content-type"] == "application/pdf"

    # Mistakes are refused; another user sees nothing of them.
    for bad in ({"iban": "FR7630006000011234567890188"}, {"holder": ""}, {"bic": "AB"}):
        assert "bank_error=" in _add(client, nodoc="1", **bad).headers["location"]
    bad_file = client.post("/settings/bank-accounts", data={"holder": "X", "iban": IBAN},
                           files={"doc": ("rib.exe", b"MZ\x90", "application/octet-stream")}, follow_redirects=False)
    assert "bank_error=" in bad_file.headers["location"]
    stranger = client_for(create_user(session, "Autre Fictif"))
    assert stranger.get(f"/settings/bank-accounts/{first.id}/rib").status_code == 404
    assert stranger.post(f"/settings/bank-accounts/{first.id}/delete").status_code == 404
    assert "FR76 3000" not in stranger.get("/settings/account").text

    # Edited, its RIB removed, deleted: the default goes to the one left.
    client.post(f"/settings/bank-accounts/{first.id}", data={"label": "Loyers", "holder": "Paul Fictif", "iban": IBAN})
    client.post(f"/settings/bank-accounts/{first.id}/doc/delete")
    session.refresh(first)
    assert first.label == "Loyers" and first.doc is None
    sci = next(account for account in accounts if account.label == "Compte SCI")
    client.post(f"/settings/bank-accounts/{sci.id}/delete")
    session.refresh(first)
    assert first.is_default and len(bank_accounts.accounts(session, owner.id)) == 1


def test_bank_details_in_the_proposal_and_the_lease_e_mails(session, owner, client_for, drafts):
    client = client_for(owner)
    _add(client)
    account = session.exec(select(BankAccount)).one()
    property_ = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire, 31000 Toulouse"}, owner, session))
    lea = candidates.add(session, property_.id, {"name": "Léa Petit", "email": "lea@example.org", "status": "visited"})

    # The proposal: the default account is ticked first; details before the signature, RIB attached.
    letter = letters_svc.create(session, owner, "accept", f"c{lea.id}")
    page = client.get(f"/letters/{letter.id}").text
    assert f'<option value="{account.id}" selected>' in _rib_menu(page)
    client.post(f"/letters/{letter.id}/mail-draft", data={"rib": str(account.id)})
    body = drafts[-1]["body"]
    assert "IBAN : FR76 3000 6000 0112 3456 7890 189" in body and "BIC : AGRIFRPP" in body
    assert body.index("IBAN") < body.rindex("Bien") and drafts[-1]["attachments"][-1] == ("rib-banque.pdf", PDF)
    # Not chosen: nothing; a refusal does not tick it.
    client.post(f"/letters/{letter.id}/mail-draft", data={"rib": ""})
    assert "IBAN" not in drafts[-1]["body"] and not drafts[-1]["attachments"]
    refusal = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    assert f'<option value="{account.id}" selected>' not in _rib_menu(client.get(f"/letters/{refusal.id}").text)
    # Another user's account cannot be used.
    other = create_user(session, "Autre Fictif")
    foreign = BankAccount(user_id=other.id, label="X", holder="X", iban=OTHER_IBAN)
    session.add(foreign)
    session.commit()
    client.post(f"/letters/{letter.id}/mail-draft", data={"rib": str(foreign.id)})
    assert "DE89" not in drafts[-1]["body"]

    # The lease's draft e-mail.
    tenant = save_tenant(session, property_.id, {"name": "Léa Petit", "email": "lea@example.org", "rent_cents": 44070,
                                                 "charges_cents": 3000, "deposit_cents": 44070,
                                                 "lease_start": date(2026, 9, 15)})
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    assert 'name="rib"' in client.get(base).text
    client.post(base, data={"action": "mail", "rib": str(account.id)})
    assert "IBAN : FR76" in drafts[-1]["body"] and drafts[-1]["attachments"][-1][0] == "rib-banque.pdf"
    assert drafts[-1]["attachments"][0][0].startswith("projet-bail")


def test_bank_details_in_the_charges_regularisation_and_rent_notices(session, owner, client_for, drafts):
    from tests.test_rent_mail import FakeSMTP

    client = client_for(owner)
    _add(client)
    account = session.exec(select(BankAccount)).one()
    property_ = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire, 31000 Toulouse"}, owner, session))
    tenant = save_tenant(session, property_.id, {"name": "Léa Petit", "email": "lea@example.org", "rent_cents": 50000,
                                                 "charges_cents": 5000, "deposit_cents": 50000,
                                                 "lease_start": date(2025, 1, 1), "rent_due_day": 5,
                                                 "rent_tracking_since": date(2026, 1, 1)})
    url = f"/properties/{property_.id}/tenants/{tenant.id}/charges/2025"
    assert client.post(f"{url}/mail", data={}).status_code == 404  # not recorded yet
    client.post(url, data={"share": "720,00", "provisions": "600,00"})
    page = client.get(url).text
    assert f'<option value="{account.id}" selected>' in _rib_menu(page)  # the tenant owes: ticked
    response = client.post(f"{url}/mail", data={"rib": str(account.id)}, follow_redirects=False)
    assert "mailed=" in response.headers["location"]
    mail = drafts[-1]
    assert mail["to"] == ["lea@example.org"] and "Régularisation des charges 2025" in mail["subject"]
    assert "Il reste donc 120,00 € à régler" in mail["body"] and "IBAN : FR76" in mail["body"]
    assert mail["attachments"] == [("rib-banque.pdf", PDF)]
    assert "Brouillon enregistré" in client.get(response.headers["location"]).text

    # Rent notices and reminders sent by e-mail give the default account (text only); receipts do not.
    FakeSMTP.sent = []
    session.add(MailAccount(user_id=owner.id, label="Perso", username="paul@gmail.com", app_password="x"))
    session.commit()
    rent_mail.send_notice(session, owner, property_, tenant, "2026-04", smtp_factory=FakeSMTP)
    notice = FakeSMTP.sent[-1]
    text = notice.get_body(("plain",)).get_content()
    assert "IBAN : FR76 3000 6000 0112 3456 7890 189" in text and text.index("IBAN") < text.index("Bien cordialement")
    assert [part.get_filename() for part in notice.iter_attachments()] == ["avis-echeance-2026-04.pdf"]
