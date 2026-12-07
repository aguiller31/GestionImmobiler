from datetime import date

from app.models import Expense, ExpenseCategory, PropertyContract
from app.services import agenda
from app.services import property_contracts as contracts
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


def _home(session):
    owner = create_user(session, "Claire")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue X"}, owner, session)
    return owner, create_property(session, owner.id, values)


def test_add_edit_pay_and_delete(client_for, session):
    owner, home = _home(session)
    client = client_for(owner)
    page = client.get(f"/properties/{home.id}/contracts").text
    assert "Aucune assurance propriétaire non occupant" in page and "Bien vacant" in page
    assert f'href="/properties/{home.id}/contracts"' in client.get(f"/properties/{home.id}").text

    bad = client.post(f"/properties/{home.id}/contracts", data={"kind": "pno", "provider": ""})
    assert bad.status_code == 400 and "assureur" in bad.text
    response = client.post(f"/properties/{home.id}/contracts", follow_redirects=False, data={
        "kind": "pno", "provider": "MAIF", "contract_number": "PNO-42", "cost": "12,50", "cost_period": "month",
        "paid_by": "landlord", "renewal_on": "2026-03-01", "phone": "05 00 00 00 00", "website": "maif.fr",
        "key_info": "Franchise 150 €"})
    assert response.status_code == 303
    pno = session.exec(select(PropertyContract)).one()
    assert pno.cost_cents == 1250 and pno.website == "https://maif.fr"
    client.post(f"/properties/{home.id}/contracts", data={
        "kind": "electricity", "provider": "EDF", "cost": "30", "cost_period": "month", "paid_by": "landlord",
        "vacancy_only": "on", "key_info": "PDL 1234"})
    page = client.get(f"/properties/{home.id}/contracts").text
    assert "PNO-42" in page and "Franchise 150 €" in page and "à votre nom en attendant" in page
    assert "Aucune assurance propriétaire" not in page
    assert "510,00" in page  # (12,50 + 30) × 12 a year

    edit = client.get(f"/properties/{home.id}/contracts?edit={pno.id}").text
    assert 'value="PNO-42"' in edit and "Modifier le contrat" in edit
    client.post(f"/properties/{home.id}/contracts/{pno.id}", data={
        "kind": "pno", "provider": "MAIF", "contract_number": "PNO-43", "cost": "150", "cost_period": "year", "paid_by": "landlord"})
    session.refresh(pno)
    assert pno.contract_number == "PNO-43" and pno.cost_period == "year"

    paid = client.post(f"/properties/{home.id}/contracts/{pno.id}/payment",
                       data={"amount": "150", "paid_on": "2026-03-02"}, follow_redirects=False)
    assert paid.status_code == 303
    expense = session.exec(select(Expense)).one()
    assert expense.category == ExpenseCategory.INSURANCE and expense.amount_cents == 15000
    assert expense.spent_on == date(2026, 3, 2) and "MAIF" in expense.label

    client.post(f"/properties/{home.id}/contracts/{pno.id}/delete")
    assert len(session.exec(select(PropertyContract)).all()) == 1 and len(session.exec(select(Expense)).all()) == 1


def test_vacancy_subscription_to_close_once_let_and_agenda(session):
    owner, home = _home(session)
    save_tenant(session, home.id, {"name": "Léa", "rent_cents": 50000, "charges_cents": 0, "deposit_cents": 0,
                                   "lease_start": date(2026, 1, 1)})
    edf = contracts.add(session, home.id, {"kind": "electricity", "provider": "EDF", "vacancy_only": True,
                                           "renewal_on": date(2024, 12, 20)})
    rows = contracts.list_for(session, home.id)
    assert contracts.summary(rows, vacant=False)["to_close"] == [edf]
    assert contracts.next_renewal(edf, date(2026, 12, 7)) == date(2026, 12, 20)
    items = [i for i in agenda.upcoming(session, [home], date(2026, 12, 7)) if i["kind"] == "contract"]
    assert items and items[0]["title"] == "Échéance : Électricité — EDF" and items[0]["date"] == date(2026, 12, 20)
    edf.end_on = date(2026, 12, 1)
    session.add(edf)
    session.commit()
    assert contracts.summary(contracts.list_for(session, home.id), vacant=False)["to_close"] == []


def test_bill_linked_to_a_contract_payment_is_not_counted_twice(client_for, session):
    from app.models import Document, DocumentCategory
    from app.services import finances

    owner, home = _home(session)
    client = client_for(owner)

    def bill(name, category=DocumentCategory.UTILITY_BILLS, day=date(2026, 3, 1)):
        row = Document(property_id=home.id, display_name=name, original_name=f"{name}.pdf", sha256=name[0] * 64,
                       mime="application/pdf", size_bytes=1, category=category, uploaded_by=owner.id,
                       doc_date=day, amount_cents=8000)
        session.add(row)
        session.commit()
        return row

    march, april = bill("Facture EDF mars"), bill("Facture EDF avril", day=date(2026, 4, 1))
    bill("Attestation assurance", DocumentCategory.CERTIFICATES)
    # The new categories: bills are on the « Factures » page, certificates are not.
    invoices = client.get(f"/properties/{home.id}/invoices").text
    assert "Facture EDF mars" in invoices and "Attestation assurance" not in invoices

    client.post(f"/properties/{home.id}/contracts", data={
        "kind": "electricity", "provider": "EDF", "cost": "80", "cost_period": "month", "paid_by": "landlord"})
    edf = session.exec(select(PropertyContract)).one()
    candidates = finances.invoice_candidates(session, home.id, 2026)
    assert {item["document"].id: item["contract"].id for item in candidates} == {march.id: edf.id, april.id: edf.id}

    client.post(f"/properties/{home.id}/contracts/{edf.id}/payment",
                data={"amount": "80", "paid_on": "2026-03-05", "invoice_id": str(march.id)})
    paid = session.exec(select(Expense)).one()
    assert (paid.contract_id, paid.document_id) == (edf.id, march.id)
    assert [item["document"].id for item in finances.invoice_candidates(session, home.id, 2026)] == [april.id]

    # A payment recorded without its bill: linked afterwards from the contract page.
    client.post(f"/properties/{home.id}/contracts/{edf.id}/payment", data={"amount": "80", "paid_on": "2026-04-05"})
    second = session.exec(select(Expense).where(Expense.document_id.is_(None))).one()
    page = client.get(f"/properties/{home.id}/contracts").text
    assert "Paiements enregistrés (2)" in page and f'/payments/{second.id}/invoice' in page
    client.post(f"/properties/{home.id}/contracts/{edf.id}/payments/{second.id}/invoice", data={"invoice_id": str(april.id)})
    session.refresh(second)
    assert second.document_id == april.id
    assert finances.invoice_candidates(session, home.id, 2026) == []
    # The same bill cannot be counted in two payments.
    twice = client.post(f"/properties/{home.id}/contracts/{edf.id}/payments/{paid.id}/invoice",
                        data={"invoice_id": str(april.id)})
    assert twice.status_code == 400 and "déjà comptée" in twice.text
    # Unlinking gives it back to Finances.
    client.post(f"/properties/{home.id}/contracts/{edf.id}/payments/{second.id}/invoice", data={"invoice_id": ""})
    assert [item["document"].id for item in finances.invoice_candidates(session, home.id, 2026)] == [april.id]
