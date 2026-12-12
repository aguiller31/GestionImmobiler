# 08 — Finances, loans and tax

Scope: expenses, yearly summary, invoices turned into expenses, bank statement import, cash flow and
yield, short-term rentals, loan amortization, French property income tax (2044, LMNP), accounting
export (FEC), tasks and agenda.

## Expenses and yearly summary

### FIN-001 Expenses

**Statement.** An expense SHALL have a date, a category, a label and an amount in cents, and MAY
have a company, its address, notes and a recoverable flag. The form SHALL validate amounts and
dates; expenses SHALL be editable and deletable.

**Verified by:**
- `tests/test_landlord_tools.py::test_expense_form_validation`
- `tests/test_landlord_tools.py::test_finance_pages_and_expense_routes`
- `tests/test_expenses_from_invoices.py::test_expense_company_address_notes_and_editing`

### FIN-002 Utility bills category

**Statement.** « Factures courantes » (electricity, water, internet...) SHALL be an expense
category, exported to account 606100 and counted as an unclassified expense for tax.

**Verified by:**
- `tests/test_expenses_from_invoices.py::test_utility_bills_are_an_expense_category`

### FIN-003 Yearly summary

**Statement.** The finances page SHALL show, per property and in total, the rent received, the
expenses by category and the net result of a year, in a constant number of queries (five), and
SHALL export it as CSV. It SHALL show the collection rate: what was received for the months already
due that year (rent and charges, not the deposit) over what was due for them. Each total SHALL show its change from the previous year (in percent, or in
euros when the previous year is empty or the change is beyond ±300 %), and a bar chart SHALL show
income and expenses month by month, with a tooltip on each bar and a table of the amounts.

**Verified by:**
- `tests/test_landlord_tools.py::test_yearly_summary_in_five_queries`
- `tests/test_landlord_tools.py::test_collection_rate_counts_only_months_already_due`
- `tests/test_landlord_tools.py::test_finances_compare_with_last_year_and_chart_the_months`

### FIN-004 Invoices to expenses

**Statement.** Invoices and bills filed as documents with an amount SHALL be offered on the finances
page to be added as expenses, with a suggested category, in a constant number of queries (three).
Purchase invoices and documents already turned into an expense or linked to a contract payment
SHALL NOT be offered. Several MAY be added at once.

**Verified by:**
- `tests/test_expenses_from_invoices.py::test_candidates_hide_purchase_invoices_and_already_added_ones`
- `tests/test_expenses_from_invoices.py::test_candidates_cost_three_queries`
- `tests/test_expenses_from_invoices.py::test_category_suggestions`
- `tests/test_expenses_from_invoices.py::test_add_selected_invoices_from_the_finances_page`

### FIN-005 Cash flow and yield

**Statement.** The finances SHALL compute, per property and year, the net income (rent without
charges, minus the landlord's non-recoverable expenses other than loan interest), the net yield on
the purchase price, and the cash flow: everything received (charges included) minus every expense
paid (recoverable ones included, loan interest excluded) minus the loan installments (insurance and
fees included).

**Verified by:**
- `tests/test_cashflow.py::test_net_yield_and_cash_flow`

## Bank

### FIN-006 Notary fees

**Statement.** A property SHALL take its notary fees as an amount or as a percentage of the
purchase price (at most 20 %). The acquisition cost (price plus fees) SHALL be the base of the
gross and net yields and of the LMNP depreciation of the building.

**Verified by:**
- `tests/test_cashflow.py::test_notary_fees_as_amount_or_percentage_raise_the_acquisition_cost`

### FIN-007 Tax view and real finances

**Statement.** The finances pages SHALL offer a « Vue fiscale », where loan interest, insurance
and fees are expenses and the capital repaid is not (stated on the page), and a « Finances
réelles » view where the year's cash flow subtracts every payment to the lender (capital,
interest, insurance and fees from the schedules of accepted loans), without counting the
recorded loan interest twice; a property without a loan in the application keeps its loan
interest expenses.

**Verified by:**
- `tests/test_cashflow.py::test_real_finances_count_every_payment_to_the_lender_once`
- `tests/test_cashflow.py::test_net_yield_and_cash_flow`

### FIN-010 Bank statement import

**Statement.** Bank statements SHALL be read from CSV (French or English number formats) and OFX.
Credits SHALL be matched to a lease by amount and tenant name, with the reasons shown; a credit
received at the end of a month SHALL be suggested for the next month's rent.

**Verified by:**
- `tests/test_bank.py::test_csv_and_ofx_are_read`
- `tests/test_bank.py::test_bank_pages`

### FIN-011 No double counting

**Statement.** Recording a suggested credit SHALL record the payment once; importing the same
statement again SHALL NOT record it twice.

**Verified by:**
- `tests/test_bank.py::test_suggestion_then_recording_is_never_doubled`

## Short-term rentals

### FIN-020 Stays

**Statement.** A property MAY record short stays (dates, platform, amount, fees). Overlapping stays
SHALL be refused; the yearly summary SHALL count nights, stays and net income, and the finances
SHALL include them.

**Verified by:**
- `tests/test_bookings.py::test_parse_validates`
- `tests/test_bookings.py::test_overlap_summary_and_finances`
- `tests/test_bookings.py::test_pages`

## Loans

### LOAN-001 Constant installments

**Statement.** The monthly installment of an amortizable loan SHALL be the annuity
`C × r / (1 − (1 + r)^−n)` with `r` the yearly rate / 12, rounded half up to the cent; a zero rate
SHALL divide the capital evenly. Each row SHALL give the interest on the remaining capital, the
capital repaid and the remaining capital; the last row SHALL absorb the roundings.

**Verified by:**
- `tests/test_loans.py::test_monthly_payment_and_schedule`

### LOAN-002 Same table as the bank

**Statement.** With borrower insurance as a yearly rate on the remaining capital, the installment
SHALL be the annuity at rate + insurance rate, constant over the loan. A first, broken period
between the release of funds and the first installment SHALL count its interest by days (/365).
Fees SHALL be shown at the release of funds. The schedule SHALL match a bank's amortization table
to the cent.

**Verified by:**
- `tests/test_loans.py::test_schedule_matches_a_bank_table_to_the_cent`

### LOAN-003 Fixed insurance

**Statement.** Insurance computed on the initial capital (or typed as a monthly amount) SHALL be the
same every month and added to the capital-and-interest annuity.

**Verified by:**
- `tests/test_loans.py::test_insurance_on_the_initial_capital_is_fixed`

### LOAN-004 Loan details form

**Statement.** The loan form SHALL save the insurance rate (thousandths of a percent) and basis, the
fees, the release and first installment dates, and the installment printed by the bank; when the
latter differs from the computed one by more than one euro, the schedule page SHALL say so.

**Verified by:**
- `tests/test_loans.py::test_loan_form_saves_the_bank_details`

### LOAN-005 Schedule page and deductible interest

**Statement.** The schedule page SHALL show totals, a by-year table and the detailed table with
year totals, and SHALL export CSV. Recording a year SHALL create or update one expense holding the
deductible costs of that year (interest, insurance, fees).

**Verified by:**
- `tests/test_loans.py::test_schedule_page_and_interest_expense`

### LOAN-006 Loans in finances

**Statement.** The finances page SHALL show, for the year, each loan's installments, interest,
insurance and fees, and whether its deductible costs are recorded and up to date.

**Verified by:**
- `tests/test_loans.py::test_finances_page_shows_the_year_of_each_loan`

## Tax

### TAX-001 Unfurnished income (form 2044)

**Statement.** For unfurnished rentals, the tax page SHALL fill the lines of form 2044 (gross rent
without charges, management fees, insurance, works, property tax, loan interest on line 250) and
compare the micro-foncier regime (30 % allowance, when allowed) with the real regime, naming the
better one. Unclassified expenses SHALL be shown apart.

**Verified by:**
- `tests/test_tax.py::test_form_2044_and_regime_choice`
- `tests/test_tax.py::test_tax_page`

### TAX-002 Land deficit

**Statement.** A deficit SHALL be split between the part deductible from global income (capped at
the legal limit, excluding interest) and the part carried forward on rental income.

**Verified by:**
- `tests/test_tax.py::test_deficit_split`

### TAX-003 Furnished income (LMNP)

**Statement.** For furnished rentals, the tax page SHALL compare micro-BIC with the real regime,
where depreciation (building without land share over 30 years, furniture over its own duration)
SHALL only reduce the result down to zero; the first year SHALL be prorated by days.

**Verified by:**
- `tests/test_tax.py::test_lmnp_micro_bic_and_depreciation`
- `tests/test_tax.py::test_first_year_depreciation_is_prorated`

### TAX-005 Deductible share of each expense

**Statement.** Each expense SHALL carry a deductible share, typed as a percentage from 0 to 100
(suggested 100, 50 or 0) or left automatic. The automatic share SHALL be 100 % for every expense
of a furnished property, and for an unfurnished one 100 % for works, condo fees, property tax,
insurance, management and loan costs, 0 % for recoverable charges, utilities and « Autre ». The
form 2044 and the LMNP figures SHALL count only the deductible share; an unfurnished « Autre » or
utilities expense left automatic SHALL be reported as unclassified.

**Verified by:**
- `tests/test_tax.py::test_deductible_share_of_each_expense`

### TAX-004 Accounting export (FEC)

**Statement.** The FEC export SHALL produce balanced entries (debit equals credit for each entry)
with the French chart of accounts.

**Verified by:**
- `tests/test_fec.py::test_fec_lines_are_balanced`

## Tasks and agenda

### FIN-030 Tasks

**Statement.** Users SHALL create, complete and delete tasks with an optional due date and property.

**Verified by:**
- `tests/test_landlord_tools.py::test_task_routes`

### FIN-031 Agenda of deadlines

**Statement.** The agenda SHALL gather every deadline (rents, revisions, tasks, leases, diagnostics,
contracts, guarantees, deposits, maintenance, candidates) in a constant number of queries (seven, plus one for the letters when candidates wait for an answer), and SHALL be
exported as a valid iCalendar file. Late deadlines SHALL be listed apart, above the coming ones, with
their count; the dashboard SHALL keep every late one (up to ten) and then the next six. A task SHALL
be marked done or postponed (tomorrow, in a week, in a month, counted from today when it is late)
from the list itself.

**Verified by:**
- `tests/test_landlord_tools.py::test_upcoming_gathers_every_deadline_in_seven_queries`
- `tests/test_landlord_tools.py::test_late_deadlines_are_listed_apart_and_all_kept_on_the_dashboard`
- `tests/test_landlord_tools.py::test_late_task_is_done_or_postponed_from_the_agenda_list`
- `tests/test_landlord_tools.py::test_ics_export_is_valid_icalendar`

### FIN-032 Time, place and people of events and tasks

**Statement.** An event SHALL accept an optional start and end time (the end after the start, and
no end without a start), a place and the people taking part; a task SHALL accept an optional time
(only with a day), a place, people and notes, and SHALL be editable afterwards. These details SHALL
show in the property's lists and on the agenda (by time within a day), and SHALL go to the
`.ics` export and the Nextcloud calendar: a timed entry from the start to the end time (one hour by
default), LOCATION, and the people and notes in the description; an entry without time stays all-day.

**Verified by:**
- `tests/test_landlord_tools.py::test_events_and_tasks_carry_time_place_people_and_notes`

### FIN-033 Lists of things to do and bring for appointments

**Statement.** Each kind of appointment (lease signing, entry inspection, exit inspection, visit,
works, general assembly) SHALL have a list of things to do and things to bring proposed by the
application, which each user MAY rewrite for themselves in « Mes listes » (one item per line, at
most 40 items of 200 characters) and reset. The agenda SHALL also show the coming candidate visits
(not refused or withdrawn) and the move-in day of a coming lease. Each agenda entry SHALL get the
list its kind or title suggests (an inspection event: entry, or exit when its title says « sortie »;
a works or assembly event; « signature », « bail », « état des lieux », « visite »… in a title; a visit;
a move-in day: entry; a lease end: exit), which the user MAY replace by another list or none for that
entry. The items SHALL be ticked on the agenda and the dashboard, saved at once, per user. Reminders:
the morning notification SHALL list, for the entries of the day and of the next day, what is left to
bring and to do; the `.ics` export and the Nextcloud calendar SHALL carry the list in the description
and two alarms, the day before and on the day.

**Verified by:**
- `tests/test_checklists.py::test_each_user_edits_their_lists_by_kind_of_appointment`
- `tests/test_checklists.py::test_agenda_appointments_get_the_list_of_their_kind_and_are_ticked`
- `tests/test_checklists.py::test_reminders_the_day_before_and_on_the_day`
