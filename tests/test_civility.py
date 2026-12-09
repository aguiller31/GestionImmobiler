"""A contact's gender: « Madame », « Monsieur » or « Madame, Monsieur » in letters and e-mails."""

from datetime import date
from io import BytesIO

from pypdf import PdfReader

from app.services import civility, lease_doc
from app.services import letters as svc
from app.services.contacts import create_contact
from app.services.revision_letter import person_name_of
from app.services.rent_mail import _hello
from app.services.template_vars import lease_values
from tests.test_letters import _letter, _property, _text
from app.services.tenancy import save_tenant
from app.services.users import create_user


def test_gender_labels_and_agreement():
    assert civility.clean("F") == "female" and civility.clean("Homme") == "male" and civility.clean("x") == "unknown"
    assert civility.salutation("female") == "Madame," and civility.salutation("other") == "Madame, Monsieur,"
    assert civility.addressed("Léa Martin", "female") == "Madame Léa Martin"
    assert civility.addressed("Sam Roux", "unknown") == "Sam Roux"
    assert [civility.agree(g, "né", "née") for g in ("male", "female", "other")] == ["né", "née", "né(e)"]


def test_contact_gender_addresses_letters_and_e_mails(session):
    owner = create_user(session, "claire")
    home = _property(session, owner)
    tenant = save_tenant(session, home.id, {"name": "Léa Martin", "email": "lea@example.org", "rent_cents": 60000,
                                             "charges_cents": 5000, "deposit_cents": 60000,
                                             "lease_start": date(2024, 1, 1)})
    letter = _letter(session, owner, "notice", f"t{tenant.id}", tone="sober")
    output, ctx = _text(session, owner, letter)
    assert ctx.gender == "unknown" and output.body.startswith("Bonjour Léa Martin,")
    assert _hello(tenant) == "Bonjour," and person_name_of(tenant) == "Léa Martin"
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(svc.letter_pdf(letter, ctx, output))).pages)
    assert "Madame, Monsieur," in text

    contact = create_contact(session, "person", "Léa Martin", owner.id, first_name="Léa", last_name="Martin",
                             gender="female")
    tenant.contact_id = contact.id
    session.add(tenant)
    session.commit()
    output, ctx = _text(session, owner, letter)
    assert output.body.startswith("Bonjour Madame Martin,")
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(svc.letter_pdf(letter, ctx, output))).pages)
    assert "Madame Léa Martin" in text and "agréer, Madame, l" in text
    assert "Madame, Monsieur" not in text
    assert _hello(tenant) == "Bonjour Madame Martin," and person_name_of(tenant) == "Madame Martin"
    values = lease_values(tenant, {}, home)
    assert (values["civilité"], values["genre"]) == ("Madame", "femme")
    options = {**lease_doc.defaults(home, tenant), "tenant_birth": "12/03/1998 à Lyon"}
    lease = "".join(page.extract_text() for page in PdfReader(BytesIO(lease_doc.lease_pdf(owner, home, tenant, options))).pages)
    assert "Madame Léa Martin, née le 12/03/1998" in " ".join(lease.split())
