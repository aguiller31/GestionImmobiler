import pytest

from app.models import MailAccount, User
from app.services import mailer


class FakeSMTP:
    sent = []

    def __init__(self, host, port):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def login(self, user, password):
        self.login_as = (user, password)

    def send_message(self, message):
        FakeSMTP.sent.append((self.host, self.port, message))


def _account(session, **values):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    account = MailAccount(user_id=user.id, label="Perso", username="alice@gmail.com", app_password="abcd", **values)
    session.add(account)
    session.commit()
    return user, account


def test_smtp_server_is_derived_from_imap_or_given(session):
    _, account = _account(session)
    assert mailer.smtp_server(account) == ("smtp.gmail.com", 465)
    account.imap_host, account.smtp_host = "imap.exemple.fr", None
    assert mailer.smtp_server(account) == ("smtp.exemple.fr", 465)
    account.smtp_host = "mail.exemple.fr:587"
    assert mailer.smtp_server(account) == ("mail.exemple.fr", 587)
    assert mailer.validate_smtp_host("") is None
    with pytest.raises(ValueError):
        mailer.validate_smtp_host("smtp.exemple.fr:99999")


def test_send_as_user_builds_and_sends_with_attachments(session):
    user, _ = _account(session)
    FakeSMTP.sent = []
    message = mailer.send_as_user(
        session, user, ["locataire@exemple.fr"], "Quittance de mars", "Bonjour,",
        attachments=[("quittance.pdf", b"%PDF-1.4")], smtp_factory=FakeSMTP,
    )
    host, port, sent = FakeSMTP.sent[0]
    assert (host, port) == ("smtp.gmail.com", 465)
    assert sent["From"] == "Alice <alice@gmail.com>"
    assert sent["To"] == "locataire@exemple.fr"
    assert [part.get_filename() for part in sent.iter_attachments()] == ["quittance.pdf"]
    assert message["Message-ID"]


def test_send_as_user_explains_missing_account_or_address(session):
    user = User(name="Bob")
    session.add(user)
    session.commit()
    with pytest.raises(ValueError, match="compte e-mail"):
        mailer.send_as_user(session, user, ["x@y.fr"], "s", "b", smtp_factory=FakeSMTP)
    user, _ = _account(session)
    with pytest.raises(ValueError, match="Aucune adresse"):
        mailer.send_as_user(session, user, [""], "s", "b", smtp_factory=FakeSMTP)
