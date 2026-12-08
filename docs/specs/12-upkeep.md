# 12 — Upkeep

Scope: mandatory diagnostics, maintenance contracts, insurance claims, property contracts
(landlord insurance, utility subscriptions).

## Diagnostics

### UPK-001 Validity rules

**Statement.** The validity of a diagnostic SHALL default to the legal rule of its kind: an energy
performance certificate (DPE) made before 2018 SHALL be valid until 31/12/2022, one made from 2018
to 30/06/2021 until 31/12/2024, a later one ten years; electricity, gas and lead six years; the
risks statement (ERP) six months; asbestos without end date. The date MAY be typed by hand. The form SHALL check the values (dates, DPE class).

**Verified by:**
- `tests/test_diagnostics.py::test_default_validity_rules`
- `tests/test_diagnostics.py::test_parse_form_checks_values`

### UPK-002 Expiries and rental ban

**Statement.** The agenda SHALL list diagnostics to renew (only the latest of each kind) and SHALL
flag as overdue a dwelling whose DPE class is banned from letting (G since 2025, F from 2028, E
from 2034). A parking space SHALL never be
subject to the rental ban.

**Verified by:**
- `tests/test_diagnostics.py::test_agenda_lists_expiries_and_rental_ban`
- `tests/test_diagnostics.py::test_parking_has_no_rental_ban`

### UPK-003 Diagnostics page

**Statement.** Diagnostics SHALL be added and deleted from the property's diagnostics page; the form
SHALL show the fields of the chosen kind only.

**Verified by:**
- `tests/test_diagnostics.py::test_page_add_and_delete`

## Maintenance

### UPK-010 Maintenance contracts

**Statement.** A maintenance contract SHALL have a label, a company, a period in months and a next
due date, validated by the form. A task SHALL be created 30 days before the due date, one cycle at
a time: no new task while the previous one is open; the next due date SHALL then move by one period.

**Verified by:**
- `tests/test_maintenance.py::test_parse_form`
- `tests/test_maintenance.py::test_tasks_are_created_one_cycle_at_a_time`
- `tests/test_maintenance.py::test_page`

## Insurance claims

### UPK-020 Declaration deadline

**Statement.** The declaration deadline of a claim SHALL count working days from the event: five in
general (water damage, fire...), two for a theft; a natural disaster SHALL have no fixed deadline
(it depends on the publication of the decree).

**Verified by:**
- `tests/test_claims.py::test_declaration_deadline_counts_working_days`

### UPK-021 Claim lifecycle

**Statement.** A claim SHALL have a kind, a title and an event date; a claim with a declaration date
SHALL be « declared ». The claims page SHALL show claims to declare, record the amounts claimed and
paid in cents, and follow the status until closed.

**Verified by:**
- `tests/test_claims.py::test_parse_form`
- `tests/test_claims.py::test_claim_lifecycle`

## Contracts and subscriptions

### UPK-030 Property contracts

**Statement.** A property SHALL list its contracts (landlord insurance « PNO », electricity, water,
internet...) with provider, number, cost per month or year, payer, renewal date, phone, website and
key information. The page SHALL warn when no landlord insurance exists and SHALL show the yearly
cost. A payment SHALL be recorded as an expense of the matching category.

**Verified by:**
- `tests/test_property_contracts.py::test_add_edit_pay_and_delete`

### UPK-031 Vacancy subscriptions

**Statement.** A subscription MAY be marked as needed only while the property is vacant; once let,
it SHALL be listed « to close ». Renewal dates SHALL appear in the agenda every year.

**Verified by:**
- `tests/test_property_contracts.py::test_vacancy_subscription_to_close_once_let_and_agenda`

### UPK-032 Bills linked to payments

**Statement.** A bill MAY be linked to a contract payment (at payment time or later); a linked bill
SHALL NOT be offered again as an expense, SHALL NOT be counted in two payments, and SHALL come back
when unlinked.

**Verified by:**
- `tests/test_property_contracts.py::test_bill_linked_to_a_contract_payment_is_not_counted_twice`
