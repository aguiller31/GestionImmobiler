# 11 — Letting

Scope: rental listings, candidates and their application documents, loan application files
(« dossiers de prêt »).

## Listings

### LET-001 Prefilled listing

**Statement.** A new listing SHALL be prefilled from the property (kind, surface, address, rent of
the current lease, key information) and its photos in their order. Template placeholders SHALL be
substituted, unknown ones SHALL be kept as typed; a value left empty SHALL leave no gap (no
« pièce(s) » without a number, no « Disponible le . »), and numbers and dates SHALL be French. The furnished inventory MAY be inserted, grouped by
room with quantities.

**Verified by:**
- `tests/test_listings.py::test_prefill_uses_property_current_tenant_key_info_and_photo_order`
- `tests/test_listings.py::test_template_substitution_keeps_unknown_placeholders`
- `tests/test_listings.py::test_description_leaves_no_gap_and_uses_french_numbers_and_dates`
- `tests/test_listings.py::test_inventory_is_inserted_by_room_and_quantity`

### LET-002 Platforms and readiness

**Statement.** Platform limits (title and text length, photo count) SHALL be read from a TOML file,
and the editor SHALL warn when the listing is not ready for a platform.

**Verified by:**
- `tests/test_listings.py::test_platform_limits_read_from_toml_and_readiness_warnings`
- `tests/test_listings.py::test_listing_editor_publication_mode_and_property_block_render`

### LET-003 Publication and outcome

**Statement.** Publishing SHALL record a snapshot of the listing with its rent in integer cents;
closing SHALL record the outcome. Duplicating a listing SHALL create a draft with the same photos and
no publication history.

**Verified by:**
- `tests/test_listings.py::test_publication_snapshot_is_integer_cents_and_close_records_outcome`
- `tests/test_listings.py::test_duplicate_is_a_draft_with_same_photos_and_no_publication_history`

### LET-004 Photos and performance

**Statement.** The listing photos SHALL be downloadable as a ZIP in the selected order with
numbered names. The listing cards SHALL be loaded with a constant number of queries.

**Verified by:**
- `tests/test_listings.py::test_photo_zip_uses_selected_order_and_expected_names`
- `tests/test_listings.py::test_listing_card_query_count_is_constant_across_list_size`

## Candidates

### LET-010 Candidates and effort ratio

**Statement.** A candidate SHALL have a name and MAY have an income, an occupation, one or more
combinable situations and a link to their online file (HTTPS only). The application SHALL compute
the ratio of income to rent, including the guarantors' incomes. The candidates pages SHALL list them
by status. A candidate's guarantors MAY be added, edited (name, relation, income, phone, e-mail,
keeping their checks) and removed. Each candidate SHALL have one panel, opened from their row,
holding their documents, letters, guarantors, retention and edit form.

**Verified by:**
- `tests/test_candidates.py::test_add_validates_and_computes_ratio`
- `tests/test_candidates.py::test_guarantors_income_ratio_and_their_own_checks`
- `tests/test_candidates.py::test_a_candidate_guarantor_can_be_edited_and_keeps_their_checks`
- `tests/test_candidates.py::test_occupation_is_saved_and_shown`
- `tests/test_candidates.py::test_several_situations_are_saved_from_checkboxes`
- `tests/test_candidates.py::test_pages`

### LET-011 Candidate data retention

**Statement.** Refused or withdrawn candidates SHALL be purged three months after their last change;
candidates still in progress SHALL be kept. The application SHALL NOT store candidates' documents,
only which ones were checked.

**Verified by:**
- `tests/test_candidates.py::test_closed_candidates_are_purged_after_three_months`

### LET-012 Lists of documents

**Statement.** The lists of documents asked to a tenant and to a guarantor SHALL be editable texts,
cleaned and parsed into sections, « one of » groups and optional items. The default lists SHALL ask
for a school certificate for students, an optional bank details form, and the validity of identity
documents. Documents forbidden by the decree of 2015 (bank statements, divorce judgement, identity
photo, ...) SHALL be flagged. Saving an unchanged list SHALL keep the default.

A section whose title contains « facultatif » SHALL make all its documents optional; by default
the candidate's current home (rent receipts or previous landlord's certificate, certificate of
accommodation) is optional.

**Verified by:**
- `tests/test_candidates.py::test_list_text_is_cleaned_and_parsed`
- `tests/test_candidates.py::test_default_lists_ask_for_school_certificate_rib_and_validity`
- `tests/test_candidates.py::test_forbidden_documents_are_flagged`
- `tests/test_candidates.py::test_save_keeps_default_as_none`
- `tests/test_candidates.py::test_documents_pages`

### LET-017 Documents asked according to the candidate

**Statement.** A line or a section title of the lists of documents MAY end with « [si …] », one or
more cases separated by commas or « ou » (accents, case and plurals ignored): salarié, CDD, intérim,
alternant, étudiant, indépendant, demandeur d’emploi, retraité, garant, sans garant, Visale. The
line or the section SHALL then be asked only of a candidate whose situations or guarantee match one
of these cases, and shown without its bracket. A case not understood SHALL refuse the list with the
possible cases. The lists SHALL also be editable from « Mes modèles ».

**Verified by:**
- `tests/test_user_templates.py::test_documents_asked_only_in_the_cases_written_in_brackets`

### LET-013 Progress

**Statement.** The progress of a candidate's file SHALL count completed sections, including each
guarantor's.

**Verified by:**
- `tests/test_candidates.py::test_progress_counts_sections_and_guarantor`

### LET-014 E-mails to candidates

**Statement.** The application SHALL draft e-mails adapted to the candidate's occupation and
situations (visit invitation, documents to send, documents received, guarantor request explaining
why), naming the property by its kind, and signed with the landlord's contact details.

**Verified by:**
- `tests/test_candidates.py::test_emails_follow_occupation_visit_documents_and_are_signed`
- `tests/test_candidates.py::test_combined_situations_fit_the_documents_and_the_e_mails`
- `tests/test_candidates.py::test_guarantor_request_explains_why`
- `tests/test_candidates.py::test_e_mails_name_the_property_by_its_kind`

### LET-015 Retaining a candidate

**Statement.** Retaining a candidate SHALL create the lease with the start date, rent, charges,
deposit and due day typed (proposed from the latest listing, else the latest lease), a contact
linked to the property as tenant, the candidate's guarantors and Visale as lease guarantees, the
occupation in the lease form and the moving-in tasks, then open the lease page. A candidate SHALL
be retained only once.

**Verified by:**
- `tests/test_lease_from_candidate.py::test_retaining_a_candidate_creates_the_lease`

### LET-016 Documents dated from today

**Statement.** The lists of documents SHALL be dated from the current date: « N derniers bulletins
de salaire », « N dernières quittances », « N derniers avis de paiement des allocations » SHALL name
the N months before the current month (French elision, year said once per run of a year), and a
line holding several documents of which some are monthly or yearly (« contrat …, et 3 derniers
bulletins de salaire », « 2 derniers bilans ») SHALL give one box per document, month and year; an
alternative (« … ou attestation ») SHALL stay one document. « De moins de N mois » SHALL give the
earliest accepted date, « des N derniers mois » the months, « dernier ou avant-dernier avis
d’imposition » the years (the year's notice from September), « l’année en cours » the school year.
Keys SHALL stay those of the lines (a month adds « #YYYY-MM »), so checks survive and a month no
longer asked is dropped when saving; a line checked as a whole SHALL still count. Progress SHALL
count each box and list the months still missing, also for each guarantor.

**Verified by:**
- `tests/test_candidate_docs_dates.py::test_payslips_are_asked_month_by_month_before_the_current_month`
- `tests/test_candidate_docs_dates.py::test_months_cross_the_year_and_other_dates_follow_today`
- `tests/test_candidate_docs_dates.py::test_progress_lists_the_months_still_missing`
- `tests/test_candidate_docs_dates.py::test_candidates_page_shows_one_box_per_month`
- `tests/test_candidate_docs_dates.py::test_month_names_take_the_elision`

## Loan application files

### LET-020 Application checklist

**Statement.** A loan application MAY be created from a template of sections; documents SHALL be
attached to sections, each document at most once per section. Progress SHALL count sections that
are filled or waived, and MAY hold several documents per section. The checklist SHALL be computed
with a constant number of queries.

**Verified by:**
- `tests/test_applications.py::test_template_application_attach_progress_and_uniqueness`
- `tests/test_applications.py::test_waived_and_multiple_documents_progress`
- `tests/test_pi_deployment.py::test_application_checklist_progress_uses_constant_query_count`

### LET-021 Links and comparison

**Statement.** Deleting a document SHALL remove its application links. Comparing offers (monthly
payment, total cost) SHALL use integer arithmetic.

**Verified by:**
- `tests/test_applications.py::test_document_deletion_cascades_application_link`
- `tests/test_applications.py::test_comparison_uses_integer_arithmetic`

### LET-022 Application ZIP

**Statement.** The application file SHALL be downloadable as a ZIP with one folder per section,
unique names, and sensitive documents only when the user asks for them.

**Verified by:**
- `tests/test_applications.py::test_zip_layout_sensitive_toggle_and_collision`

### LET-023 Reminders to answer candidates and to send refusals

**Statement.** Each user SHALL set, on the candidates page, a number of days (0 to 60, 7 by
default, 0: no reminder) after which the agenda reminds them to answer a candidate still waiting
(« Répondre à … »), counted from the last news from them: the candidate added or changed, a visit
held, the last letter sent to them; no reminder SHALL be given while a visit is planned, nor for
refused or withdrawn candidates. Once a candidate is retained, the agenda SHALL remind to send a
refusal to the candidates who applied before and are still waiting (« Envoyer un refus aux N autres
candidats », dated the day of the choice, late afterwards), until they are all refused or withdrawn;
those SHALL then get no « Répondre à » reminder. Like any agenda entry, these reminders SHALL go to
the dashboard, the morning notification, the weekly summary, the `.ics` export and Nextcloud.

**Verified by:**
- `tests/test_candidate_reminders.py::test_a_reminder_to_answer_a_candidate_after_some_days`
- `tests/test_candidate_reminders.py::test_a_reminder_to_send_refusals_once_a_candidate_is_retained`
