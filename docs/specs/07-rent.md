# 07 — Rent

Scope: monthly rent tracking, full and partial payments, receipts and rent notices (PDF and
e-mail), reminders, annual revision (IRL), recoverable charges settlement, rent control cap.

## Tracking

### RENT-001 Due date

**Statement.** Each lease SHALL have a due day (1 to 31). In a shorter month the due date SHALL be
the last day of that month.

**Verified by:**
- `tests/test_rent.py::test_due_date_clamps_to_short_months`

### RENT-002 Overdue rent

**Statement.** A month SHALL be overdue only when it is unpaid and the due date has passed (the
due day itself is not late).

**Verified by:**
- `tests/test_rent.py::test_overdue_only_after_due_day_and_when_unpaid`

### RENT-003 Tracked months

**Statement.** Months SHALL be tracked from the tracking start (default: the lease start month) up
to the last finished month, and SHALL stop at the lease end.

**Verified by:**
- `tests/test_rent.py::test_tracked_months_respect_tracking_start_and_lease_end`

### RENT-004 Tenant form

**Statement.** The tenant form SHALL save and validate the due day and SHALL default the tracking
start to the lease start.

**Verified by:**
- `tests/test_rent.py::test_tenant_form_validates_due_day_and_defaults_tracking_start`
- `tests/test_rent.py::test_tenant_form_saves_due_day`

### RENT-005 Overdue list and warnings

**Statement.** The overdue rents of all the user's properties SHALL be listed in a constant number
of queries (two). The dashboard and the property page SHALL warn about them and SHALL let the user
mark a month as paid.

**Verified by:**
- `tests/test_rent.py::test_overdue_rents_lists_unpaid_past_months_in_two_queries`
- `tests/test_rent.py::test_dashboard_and_property_warnings_and_mark_as_paid`

### RENT-006 Payments inside the lease

**Statement.** A payment for a month outside the lease SHALL be refused.

**Verified by:**
- `tests/test_rent.py::test_set_payment_rejects_months_outside_the_lease`

### RENT-007 Amounts of the time

**Statement.** A paid month SHALL keep the rent and charges in force when it was paid; a later
revision SHALL NOT change it. Marking it unpaid SHALL clear the snapshot.

**Verified by:**
- `tests/test_landlord_tools.py::test_paid_month_keeps_the_amounts_of_the_time`

### RENT-008 Partial payments

**Statement.** Several partial payments MAY be recorded for one month; the month SHALL become paid
when their sum reaches the amount due. Finances SHALL count the amounts actually received.

**Verified by:**
- `tests/test_landlord_tools.py::test_partial_payments_add_up_until_the_month_is_paid`
- `tests/test_landlord_tools.py::test_partial_payment_routes_and_receipt`
- `tests/test_landlord_tools.py::test_finances_count_partial_payments`

### RENT-015 Rent strip

**Statement.** A tenant's rents SHALL show as one line of the last twelve months, oldest on the left,
each month marked received, partly received, late, due today or to come (by a sign as well as a
colour). A month SHALL open its detail (amounts due and received, date) with its actions: mark it
received or cancel, record a partial amount, open its receipt. Older months SHALL be folded.

**Verified by:**
- `tests/test_landlord_tools.py::test_rent_strip_shows_the_last_twelve_months_on_one_line_with_detail_on_click`

### RENT-009 First month paid at signing

**Statement.** When rent is followed from the start of the lease, its first month SHALL be due on
the day the lease starts (signing), whatever the due day, and SHALL ask the rent and charges in
proportion to the days of the lease in that month plus the security deposit. It SHALL be listed
as soon as the lease is recorded, even when the lease starts later, SHALL NOT be late before that
day, SHALL be shown as « à encaisser aujourd’hui » on that day and as late from the next day. The
card SHALL show the detail (period, prorated rent and charges, deposit, total). Its notice SHALL
ask the same total for the signing day. Once received, the amounts SHALL be kept with the month;
the rent and charges SHALL be counted first in what is received, and the deposit SHALL NOT be
counted as rent in the finances or the receipts. A bank credit of that total SHALL be suggested for
the first month.

**Verified by:**
- `tests/test_rent.py::test_first_month_is_due_at_signing_prorated_with_the_deposit`
- `tests/test_rent.py::test_first_month_of_a_lease_starting_on_the_first_is_whole`
- `tests/test_bank.py::test_transfer_at_signing_goes_to_the_first_month`
- `tests/test_rent_mail.py::test_reminders_list_overdue_months_and_are_sent`

### RENT-014 Last month in proportion

**Statement.** When a lease ends before the last day of a month, the rent and charges due for that
month SHALL be in proportion to the days of the lease in it (from its start when it begins the same
month), rounded to the cent, and frozen with the payment like any month; the month SHALL say so.

**Verified by:**
- `tests/test_rent.py::test_last_month_of_a_lease_is_prorated_to_its_end`

## Receipts, notices and reminders

### RENT-010 Receipts

**Statement.** A rent receipt (« quittance ») SHALL only be produced for a paid month of a property
the user can access; a partially paid month SHALL produce a receipt of the amount received
(« reçu »). The PDF SHALL be valid, keep French accents, and MAY be downloaded or sent by e-mail.

**Verified by:**
- `tests/test_landlord_tools.py::test_receipt_only_for_paid_months_of_own_properties`
- `tests/test_rent_mail.py::test_pdf_is_valid_and_keeps_accents`
- `tests/test_rent_mail.py::test_receipt_pdf_download_and_send`
- `tests/test_rent_mail.py::test_no_receipt_for_unpaid_month`

### RENT-011 Parking receipts

**Statement.** The receipt of a parking space SHALL name the space and refer to the Civil Code, not
to the 1989 residential lease law.

**Verified by:**
- `tests/test_rent_mail.py::test_parking_receipt_names_the_space_and_the_code_civil`

### RENT-012 Rent notices and automatic sending

**Statement.** A rent notice (« avis d'échéance ») SHALL be produced for the coming month and MAY be
e-mailed. Per lease, the user MAY turn on automatic sending of notices and receipts; automatic
sending SHALL be idempotent (never twice for the same month).

**Verified by:**
- `tests/test_rent_mail.py::test_notice_month_and_sending`
- `tests/test_rent_mail.py::test_automatic_sending_is_idempotent`
- `tests/test_rent_mail.py::test_tenant_form_saves_automatic_flags`

### RENT-013 Reminders

**Statement.** A reminder SHALL list the overdue months and MAY be e-mailed to the tenant. No
reminder SHALL be offered when everything is paid.

**Verified by:**
- `tests/test_rent_mail.py::test_reminders_list_overdue_months_and_are_sent`
- `tests/test_rent_mail.py::test_no_reminder_when_everything_is_paid`

## Annual revision

### RENT-020 Revision date and amount

**Statement.** The rent SHALL be revisable once a year on the lease anniversary or on the revision
day set in the lease, never backdated beyond one year, and not after the lease end. The new rent
SHALL be `rent × new index / old index`, rounded half up to the cent; a lower index SHALL lower the
rent. Index values SHALL be validated.

**Verified by:**
- `tests/test_landlord_tools.py::test_revision_dates_and_amounts`
- `tests/test_landlord_tools.py::test_revision_day_set_in_the_lease`

### RENT-021 Applying and skipping a revision

**Statement.** Applying a revision SHALL update the rent and record it in the history. The landlord
MAY skip a revision; the suggestion SHALL then move to the next year and leave the agenda.

**Verified by:**
- `tests/test_landlord_tools.py::test_revision_route_updates_rent_and_history`
- `tests/test_landlord_tools.py::test_skipping_a_revision_moves_the_suggestion_to_next_year`
- `tests/test_landlord_tools.py::test_skip_revision_routes_and_agenda`

### RENT-022 Revision letter

**Statement.** The application SHALL produce the revision letter as a PDF (indices, calculation,
new rent, landlord signature) and an e-mail draft with the letter attached.

**Verified by:**
- `tests/test_landlord_tools.py::test_revision_letter_pdf_and_draft_with_the_letter`

## Charges and rent control

### RENT-030 Charges settlement

**Statement.** The yearly settlement of recoverable charges SHALL sum the recoverable expenses of
the year, prorate them by days of occupation, compare them with the provisions actually received
(as paid at the time) and show the balance due by or to the tenant.

**Verified by:**
- `tests/test_landlord_tools.py::test_charge_statement_prorates_by_days_and_compares_provisions`
- `tests/test_landlord_tools.py::test_charge_settlement_routes`

### RENT-033 First months regularised with the next year

**Statement.** The regularisation of a lease's first year, when the lease is still running at its
end, MAY be deferred to the next year: the next year's statement SHALL then add the deferred
period's share and provisions and start at the lease's start; the deferral SHALL be undone only
while the next year's regularisation is not settled, and SHALL be refused for any other year.

**Verified by:**
- `tests/test_landlord_tools.py::test_first_months_regularisation_deferred_to_next_year`

### RENT-031 Rent control cap

**Statement.** A property MAY have a reference rent and an increased reference rent per m²
(validated: the maximum SHALL NOT be below the reference). When it is set, the application SHALL
compute the cap (increased reference × surface) and SHALL warn when the rent excludes charges
exceeds it.

**Verified by:**
- `tests/test_rent_control.py::test_parse_reference_rents`
- `tests/test_rent_control.py::test_cap_alert_and_lease`

### RENT-032 Bank accounts and RIB in the e-mails asking for a payment

**Statement.** Each user SHALL be able to record several bank accounts in « Mes réglages » (name,
holder, IBAN checked with its ISO 13616 key, optional BIC and bank) and attach to each the RIB
document of the bank (PDF, PNG or JPEG, 5 MB at most); one SHALL be the default. Another user SHALL
see nothing of them. The e-mails prepared for a letter (the proposal ticks the default account
first), the lease's draft, the lease dossier, the annexes after signing and the charges
regularisation (new « Préparer l'e-mail au locataire », ticked when the tenant owes) SHALL offer the
user's accounts: the account chosen SHALL be written before the signature (holder, IBAN spaced, BIC,
bank) and its RIB document attached; none chosen, nothing is added. The rent notices and reminders
sent by e-mail SHALL give the default account's details (without the document); receipts SHALL NOT.

**Verified by:**
- `tests/test_bank_accounts.py::test_iban_check_and_formatting`
- `tests/test_bank_accounts.py::test_several_accounts_per_user_with_their_rib`
- `tests/test_bank_accounts.py::test_bank_details_in_the_proposal_and_the_lease_e_mails`
- `tests/test_bank_accounts.py::test_bank_details_in_the_charges_regularisation_and_rent_notices`
