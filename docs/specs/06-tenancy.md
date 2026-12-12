# 06 — Tenancy

Scope: leases and tenants, co-tenants, guarantors, lease documents, synchronisation between the
lease and the tenant's contact card, security deposit, personal data retention, tenant portal.

## Leases

### TEN-001 Current tenant and rental status

**Statement.** The current tenant of a property SHALL be the latest lease active today; a property
without one SHALL be vacant. The rental status SHALL show the lease start and, when known, its end.

**Verified by:**
- `tests/test_tenancy.py::test_current_tenant_selects_latest_active_lease_and_vacancy_returns_none`
- `tests/test_tenancy.py::test_rented_status_includes_start_and_end_dates`

### TEN-002 Lease and event forms

**Statement.** The tenant form SHALL validate money as euros with up to two decimals (stored in
cents), dates, and the kind of a property event; invalid input SHALL be refused with a French
message next to the form.

**Verified by:**
- `tests/test_tenancy.py::test_tenant_and_event_forms_validate_money_dates_and_event_kind`

### TEN-003 Property page and emergency sheet

**Statement.** The property page and its printable emergency sheet SHALL show the current tenant
and the key information.

**Verified by:**
- `tests/test_tenancy.py::test_property_page_and_emergency_sheet_render_with_tenant_and_key_info`

### TEN-004 Lease document

**Statement.** The application SHALL generate a lease PDF holding the lease terms (parties,
property, rent, charges, deposit, duration), with defaults taken from the property. The lease MAY
be downloaded or saved as a document of the property. A parking space SHALL get a contract under
the Civil Code instead of a residential lease. The description of the home (rooms, habitat, legal
regime, lot and shares, construction period, fiscal id, heating, hot water, annexes, common
equipment, internet, DPE class, occupants, furniture, equipment) SHALL be kept on the property
(« Descriptif pour le bail ») and fill every lease of the property; changing it in a lease SHALL
update the property.

**Verified by:**
- `tests/test_lease_doc.py::test_parse_form_defaults_follow_the_property`
- `tests/test_lease_doc.py::test_lease_pdf_contains_the_lease_terms`
- `tests/test_lease_doc.py::test_lease_page_download_and_save`
- `tests/test_lease_doc.py::test_parking_gets_a_civil_code_contract`
- `tests/test_lease_doc.py::test_home_description_is_kept_on_the_property_and_fills_every_lease`
- `tests/test_lease_doc.py::test_migration_moves_the_latest_lease_description_to_the_property`

### TEN-005 Draft lease and lease to sign

**Statement.** The housing lease SHALL follow the sections of the standard lease (parties with
the tenant's identity details, consistency of the home, destination, furniture of a furnished
home per décret 2015-981, dates and notices, rent, revision, charges, payment, first payment,
deposit, solidarity and termination clauses, obligations, notifications, special clauses,
information, annexes). Rent and deposit SHALL be written in French words and in figures. Two
versions SHALL be produced from the same form: a draft, marked « PROJET DE BAIL » on every page,
without signature blocks, ending with what the tenant prepares for the signing; and the lease to
sign, with numbered pages, an initials zone and one signature block per party. The form values
SHALL be stored with the lease so that both versions say the same thing. The draft MAY be attached
to an e-mail saved in the user's drafts.

**Verified by:**
- `tests/test_lease_from_candidate.py::test_amounts_are_written_in_french_words`
- `tests/test_lease_from_candidate.py::test_draft_and_final_lease_differ`
- `tests/test_lease_from_candidate.py::test_lease_options_are_kept_between_draft_and_final`
- `tests/test_lease_from_candidate.py::test_draft_e_mail_attaches_the_draft`
- `tests/test_lease_from_candidate.py::test_first_letting_and_furnished_but_not_meuble`

The kind of home SHALL be one of: unfurnished; furnished (with the items of décret 2015-981,
title I bis); unfurnished with some furniture, whose lease lists the furniture provided and
states that it is not a furnished letting under article 25-4 (title I rules: duration, deposit,
notice). « First letting since the acquisition » SHALL replace the previous tenant's rent.

### TEN-006 Revision, charges and household waste tax clauses

**Statement.** The lease SHALL state a yearly rent revision on the IRL; the reference quarter
SHALL default to the 3rd quarter last published at the lease start (the previous year's before
15 October) and SHALL be printed in bold. Charges SHALL default to a monthly provision; the yearly
settlement on actual expenses, any shortfall being paid by the tenant, SHALL be printed in bold.
A clause, on by default, SHALL state in bold that the household waste tax (TEOM) is paid on top,
with its proof, when the landlord chose to claim it (1 November by default, see TEN-026); a task
SHALL remind the landlord to send it.

**Verified by:**
- `tests/test_lease_from_candidate.py::test_irl_quarter_defaults_to_the_latest_third_quarter`
- `tests/test_lease_from_candidate.py::test_draft_and_final_lease_differ`
- `tests/test_lease_from_candidate.py::test_key_clauses_are_in_bold`

### TEN-008 Termination clause and visits

**Statement.** The termination clause SHALL list, in bold, the four cases of article 24 of the
loi of 6 July 1989: unpaid rent or charges and unpaid deposit (six weeks after a payment order),
no insurance at the signing then every year (one month after an order), neighbourhood
disturbance established by a final court decision; followed by the legal mentions (order served
by a commissaire de justice, solidarity housing fund, CCAPEX, payment delays from the judge,
insurance taken by the landlord, effects of late payments and cheques). The lease SHALL let the
landlord show the home two hours per working day for a sale or a new letting, at agreed hours or
else between the hours set in the form (17 h and 19 h by default).

**Verified by:**
- `tests/test_lease_from_candidate.py::test_termination_clause_carries_the_legal_mentions`
- `tests/test_lease_from_candidate.py::test_key_clauses_are_in_bold`
- `tests/test_lease_from_candidate.py::test_draft_and_final_lease_differ`

### TEN-007 Signing and moving in

**Statement.** The application SHALL compute the first rent in proportion to the days left in the
starting month (half-up rounding) and the transfer due at signing (deposit plus first rent and
charges). It SHALL offer, once per lease, the moving-in tasks: transfer received at signing, home
insurance certificate received, electricity contract in the tenant's name (naming vacancy-only
energy contracts to close), entry inspection, and the TEOM proof to send on 1 November.
The draft lease, the e-mail sending it and the lease page SHALL give the same list of what to
prepare for the signing (the documents of the rental file still missing and not optional, the
home insurance certificate required on the day of the signing, the transfer, identity documents,
the guarantee deed or Visale visa, the electricity contract) and the same steps of the signing.

**Verified by:**
- `tests/test_lease_from_candidate.py::test_first_rent_is_prorated_and_paid_with_the_deposit`
- `tests/test_lease_from_candidate.py::test_entry_tasks_are_created_once`
- `tests/test_lease_from_candidate.py::test_signing_list_names_missing_documents_and_insurance`

## Tenant contact card

### TEN-010 Lease and contact stay in sync

**Statement.** The tenant's e-mail SHALL be the same on the lease and on the contact card: editing
it on either side (contact page, contact form, lease form) SHALL update the other, the new address
SHALL become the main one, and removing the main address SHALL fall back to the next one. Leases
without contact SHALL be linked to a contact of the same name.

**Rationale.** Receipts and reminders were sent to an old address.

**Verified by:**
- `tests/test_contact_lease_sync.py::test_editing_the_contact_email_updates_the_lease`
- `tests/test_contact_lease_sync.py::test_contact_form_edit_updates_the_lease`
- `tests/test_contact_lease_sync.py::test_lease_edit_makes_the_new_email_the_main_one`
- `tests/test_contact_lease_sync.py::test_removing_the_main_email_falls_back_to_the_next`
- `tests/test_contact_lease_sync.py::test_leases_without_contact_are_linked_by_name`
- `tests/test_contact_lease_sync.py::test_contact_page_edit_reaches_an_unlinked_lease`

### TEN-011 Link to the tenant's contact page

**Statement.** Tenant rows on the property page SHALL link to the tenant's contact page.

**Verified by:**
- `tests/test_contact_lease_sync.py::test_tenant_rows_link_to_the_contact_page`

### TEN-012 Former roles

**Statement.** A contact's role on a property MAY be former (explicitly or because its end date has
passed); its label SHALL then read « Ancien ... » and every role SHALL have such a label. Former
roles SHALL be listed apart on the pages.

**Verified by:**
- `tests/test_former_roles.py::test_labels`
- `tests/test_former_roles.py::test_former_roles_pages`

## Co-tenants and guarantors

### TEN-020 Co-tenants

**Statement.** A lease MAY have co-tenants with a share of the rent in basis points; the shares
SHALL NOT exceed 100 % and names and numbers SHALL be validated. When a co-tenant leaves, they
SHALL stop being listed from the day after, and their joint liability SHALL end six months after
the leave date. Co-tenants SHALL appear on the lease PDF.

**Verified by:**
- `tests/test_cotenants.py::test_shares_and_validation`
- `tests/test_cotenants.py::test_leaving_ends_solidarity_six_months_later`
- `tests/test_cotenants.py::test_routes_and_lease_pdf`

### TEN-021 Guarantors

**Statement.** A lease MAY have guarantees: a person (with an optional limit in cents), Visale
(Action Logement, with its reference) or a rent default insurance (GLI). Kind and amounts SHALL be
validated. A guarantee MAY have an end date. Their names SHALL appear on the lease, the end date SHALL appear in the agenda, and they
MAY be added, listed, edited and deleted. Anonymizing the tenant SHALL remove their guarantors.

**Verified by:**
- `tests/test_guarantees.py::test_add_validate_and_names_for_the_lease`
- `tests/test_guarantees.py::test_end_date_in_agenda`
- `tests/test_guarantees.py::test_routes_add_list_and_delete`
- `tests/test_guarantees.py::test_anonymizing_the_tenant_removes_guarantors`
- `tests/test_guarantees.py::test_a_guarantee_can_be_edited`

### TEN-022 Information sheets and guarantor's deed

**Statement.** For a housing lease, the application SHALL produce, prefilled with what is known from
the lease, its guarantees and the retained candidate's file (name, contact details, address,
situation, income, relation), and with blanks for the rest:
- an information sheet for each tenant and each guarantor, certified « Lu et approuvé » and signed;
  no social security number SHALL be asked;
- for each guarantor (caution personne physique), a deed of joint and several guarantee worded as
  the official model of service-public.gouv.fr (whose address it gives): the rent and its revision
  terms (IRL quarter, revision date), the amount of the commitment in words and in figures (the
  guarantee's limit, else rent and charges over the first term), its duration, the penultimate
  paragraph of article 22-1 of the loi du 6 juillet 1989 and article 2297 of the Code civil. It
  SHALL state in bold that it is signed by hand before the lease is signed.

For each guarantor, the landlord SHALL be able to choose what is prefilled (address, phone and
e-mail, relation, income, rent and revision, amount, duration); what is not is left blank to be
written by hand. The choice SHALL be kept with the lease (by guarantor name) and used by the
downloads and the draft e-mail.

Guarantors of the candidate's file SHALL be included even when not yet on the lease. The forms
SHALL be downloadable by the property's members, attached to the e-mail sending the draft lease,
listed in bold in what is prepared for the signing and in the signing steps, and their receipt
SHALL be an entry task. The lease SHALL state in bold that the deed is signed by hand.

**Verified by:**
- `tests/test_surety_docs.py::test_guarantor_is_prefilled_from_the_lease_and_the_candidate_file`
- `tests/test_surety_docs.py::test_info_sheets_hold_what_is_known_and_blanks_for_the_rest`
- `tests/test_surety_docs.py::test_surety_act_restates_rent_and_revision_and_must_be_signed_by_hand`
- `tests/test_surety_docs.py::test_signing_list_draft_and_e_mail_ask_for_the_signed_forms`
- `tests/test_surety_docs.py::test_forms_are_downloaded_by_the_owner_only`
- `tests/test_surety_docs.py::test_parts_of_a_guarantor_forms_can_be_left_blank`

### TEN-023 Lease clauses and options

**Statement.** The housing lease SHALL gather the clauses of the standard lease and of the example
leases. Always printed: the agency fees (none, no intermediary), personal occupation as main
residence, access for urgent works, the smoke detector, the ban on first-category dogs, the
furniture's damage and breakdowns (furnished or equipped home), the asbestos file of a
co-ownership and, for co-tenants, the end of a leaving co-tenant's solidarity (six months at
most) and the deposit returned when the last one leaves.

As options on the lease form: no drilling of tiles and free ventilation (checked by default),
yearly boiler maintenance, chimney sweeping and heat pump servicing with proof, garden, gutters,
pool and pavement upkeep, an individual sewage system, sublet allowed, the tenant's company domiciled, the landlord's insurance on the
co-tenants' behalf (co-tenancy only), electronic registered letters, mixed professional and
residential use, a rent supplement (rent control), a rent increase after the landlord's
improvement works, a decrease for the tenant's works and the energy savings contribution
(unfurnished only). Two annexes SHALL be offered: the rental permit and the neighbourhood rents.

A furnished home SHALL be leasable as a bail mobilité (1 to 10 months, with one of the reasons of
the law's titre Ier ter): no renewal, no notice by the landlord, no revision, flat-rate charges, no deposit
(refused when the lease holds one), no deposit bullet in the termination clause; the guarantor's
default amount covers its months; co-tenants of a bail mobilité are not jointly liable.

The rules cited SHALL hold against service-public.gouv.fr: a furnished home's smoke detector is
kept by the landlord (by the tenant otherwise); a rent supplement can be contested within a year of
the signing and is refused for a home rated F or G; article numbers that could not be checked are
not printed.

**Verified by:**
- `tests/test_lease_clauses.py::test_standard_clauses_are_always_in_the_lease`
- `tests/test_lease_clauses.py::test_optional_clauses_follow_the_form`
- `tests/test_lease_clauses.py::test_colocation_clauses`
- `tests/test_lease_clauses.py::test_bail_mobilite`
- `tests/test_lease_clauses.py::test_cited_rules_checked_against_service_public`

### TEN-024 Lease form: suggestions and draft

**Statement.** Next to the free fields of the lease form (nationality, family situation,
construction period, heating, hot water, private annexes, common equipment, internet, equipment,
furniture, charges, payment method, visit hours, works, special clauses, DPE class, total of the
co-ownership shares), the application SHALL offer suggestions to tick: several for a list, one
for a single value. What is ticked SHALL be printed before what is typed; for a single value, what
is typed replaces the ticked one. The co-ownership shares SHALL be typed in figures and printed in
figures and in words (« 120/10 000es (cent vingt dix-millièmes) »).

The form SHALL be saved as a draft on each change without leaving the page, and by a button; it
SHALL be found as left when the page is opened again. A button SHALL bring it back to the
defaults, keeping the guarantors' prefill choices.

**Verified by:**
- `tests/test_lease_clauses.py::test_suggestions_ticked_are_printed_with_what_is_typed`
- `tests/test_lease_clauses.py::test_lease_draft_is_saved_and_resumed`

### TEN-025 Draft lease layout and furniture in the annex

**Statement.** The draft lease SHALL end with « À prévoir pour la signature » on a page of its
own. What is indispensable on the signing day (missing documents, insurance, the guarantors'
forms) SHALL be highlighted in yellow; what is completed on the day of the deed (place and date of
the deed, date of the signatures, meter readings, handing over of the keys) in orange, with a
legend. The lease to sign SHALL have no highlight. Highlights SHALL follow the text (Helvetica
font metrics).

An option SHALL leave the furniture of a furnished home (or of an unfurnished home with some
furniture) out of the lease body, or name only part of it: the lease then refers to the inventory and detailed state of the
furniture, drawn up when the keys are handed over, signed by the parties and annexed (article 25-5
of the loi du 6 juillet 1989), which is part of the lease and prevails over the furniture named; the inventory annex is then
ticked.

**Verified by:**
- `tests/test_lease_clauses.py::test_draft_ends_with_the_signing_page_highlighted`
- `tests/test_lease_clauses.py::test_inventory_can_stand_in_the_annex_only`

### TEN-027 Lease file with its annexes

**Statement.** « Dossier du bail » SHALL join in one PDF a contents page, the lease to sign and,
in the lease's order, the file of each annex ticked on the lease form. Each file SHALL be found
without typing: the document linked to the latest diagnostic of that kind, the signed scan of the
tenant's entry report, else the newest document whose name holds the annex's usual words; the
inventory of a furnished home SHALL be printed from the inventory when no document is found.
Each choice SHALL be changeable among the property's PDF, JPEG and PNG documents, or left out,
and kept for next time. A left-out annex SHALL be named on the contents page as handed over
apart. Images SHALL become a page each; the PDF SHALL carry one bookmark per piece. A file that
cannot be read SHALL stop the generation with its name. The file SHALL be downloaded, saved in
« Locataires et baux », or attached to an e-mail draft to the tenant.

**Verified by:**
- `tests/test_lease_bundle.py::test_bundle_finds_each_annex_file_and_joins_them_after_the_lease`

### TEN-028 Signed lease and annexes sent by e-mail

**Statement.** In « Dossier du bail », an annex SHALL also be markable « Transmise par e-mail après
la signature »: it is then left out of the PDF and named on the contents page under the annexes
sent by e-mail (never the lease itself). « Envoi après la signature » SHALL prepare one e-mail
draft carrying, as separate attachments: the scanned signed lease (found by its name, never a
« projet »), each guarantor's signed surety deed, the annexes marked « Transmise par e-mail » (each
file found as in the lease file) and any other document of the property ticked by hand. Each file
SHALL be changeable among the property's documents and each piece untickable; the recipients
SHALL be the tenant, the co-tenants still there and the guarantors with an e-mail address, each
untickable, plus addresses typed by hand (checked). The message SHALL be editable and followed by
the list of attachments and the landlord's signature. The choices SHALL be kept for next time.
Nothing ticked, no recipient, an unknown document, an invalid address or files over 20 MB SHALL
be refused with a message.

**Verified by:**
- `tests/test_lease_bundle.py::test_annexes_sent_by_email_and_the_mail_after_signing`

### TEN-029 Inventory with photos sent after the signing

**Statement.** When the home has an inventory, « Envoi après la signature » SHALL offer the
inventory printed by the application as one of its files, unticked until chosen (ticked by default
when the lease file marks the inventory « Transmise par e-mail »): rooms, items, quantities and
conditions, each room followed by its items' photos with their crop and drawing applied, a photo
shown the same way for several items printed once and captioned with all of them. Photos SHALL be
scaled down (900 px at most) to keep the e-mail light; a photo whose file is gone is left out. A
document of the property MAY be chosen instead, and the PDF SHALL be viewable before sending.

**Verified by:**
- `tests/test_lease_bundle.py::test_inventory_with_photos_in_the_mail_after_signing`

### TEN-052 List of recoverable charges printed for the lease

**Statement.** The lease annex « Liste des charges récupérables » SHALL be printable by the
application: the annex of the décret n° 87-713 du 26 août 1987 word for word (sections I to VIII),
followed by a summary of its articles 2 and 3 (staff costs at 75 %, 40 % or in full, replacement of
equipment, individual installations), headed with the property and the tenant. When no file of the
property is found for it, the lease file SHALL use it by default; « Envoi après la signature » SHALL
offer it the same way when the annex is marked « Transmise par e-mail ». A document of the property
MAY be chosen instead, and the PDF SHALL be viewable on its own.

**Verified by:**
- `tests/test_lease_bundle.py::test_list_of_recoverable_charges_printed_for_the_lease`

### TEN-053 List of recoverable charges adapted to the home

**Statement.** For each lease, the landlord MAY leave out of the printed list the sections of the
decree without object for the home (at least one SHALL be kept); the list SHALL then name them as
not reproduced. The notes on articles 2 and 3 MAY be hidden, and a précision of the landlord (2,000
characters at most) MAY be added after the list. Nothing SHALL be added to the decree's list, which
is limitative. The choices SHALL be kept with the lease.

**Verified by:**
- `tests/test_lease_bundle.py::test_list_of_recoverable_charges_can_leave_out_sections_without_object`

### TEN-026 When the household waste tax is claimed

**Statement.** The household waste tax (TEOM), a recoverable charge for which no date is set by
law, SHALL be claimed as the landlord chooses: each year at a fixed date (1st November by default,
another date ticked or typed), as soon as the property tax notice is received, with the yearly
charges adjustment, or included in the monthly provision and adjusted each year. The lease, the
entry task (its title and due date) and the signing steps SHALL follow that choice. It is not
claimed apart with flat-rate charges or a bail mobilité.

**Verified by:**
- `tests/test_lease_clauses.py::test_teom_is_claimed_when_the_landlord_chooses`

## Security deposit

### TEN-030 Return deadline and penalty

**Statement.** The deposit SHALL be due back one month after the keys are returned when the exit
inspection matches the entry one, two months otherwise. Each started month of delay SHALL add a
penalty of 10 % of the monthly rent. The statement SHALL subtract the listed deductions; when they
exceed the deposit, the amount owed by the tenant SHALL be shown instead.

**Verified by:**
- `tests/test_deposit.py::test_deadline_and_late_months`
- `tests/test_deposit.py::test_statement_with_deductions_and_penalty`
- `tests/test_deposit.py::test_parse_form_validates`

### TEN-031 Deposit page

**Statement.** The deposit page SHALL save the return, produce a PDF statement and put the deadline
in the agenda.

**Verified by:**
- `tests/test_deposit.py::test_page_save_pdf_and_agenda`

### TEN-032 Tenant's home insurance certificate

**Statement.** For a current lease of a dwelling (not a parking space nor a cellar), the agenda and
the tenant card SHALL ask for the tenant's home insurance certificate a year after the last one
received, or on the next lease anniversary when none was recorded; it SHALL be late once that day
has passed. « Reçue » SHALL record today's date (a date in the future is refused) and move the
reminder a year later.

**Verified by:**
- `tests/test_tenant_insurance.py::test_insurance_certificate_is_asked_every_year`
- `tests/test_tenant_insurance.py::test_insurance_reminder_in_agenda_and_received_from_the_card`

## Personal data

### TEN-033 End-of-lease protocol

**Statement.** « Départ du locataire » on a lease SHALL produce a « Protocole de fin de location »
to be signed by the landlord and the tenant (« Lu et approuvé »), prefilled and editable: the
notice date and its usual end (one month for a parking space, a cellar, a furnished home, a
mobility or student lease; three months otherwise), the end agreed, and, when it comes before the
end of the notice, the early end by mutual consent (article 1193 of the Code civil; for a home,
the landlord accepting a notice shorter than article 15 of the loi du 6 juillet 1989) with the
optional waiver of the rest of the notice; the keys, badges and remotes of the tenant handed back
(ticked one by one); the rent and charges of the last month in proportion to its days, what was
paid for it and later, and the refund or the amount still owed; the deposit returned (from the
deposit statement unless typed); the total paid to the tenant and how; and an optional « solde de
tout compte ». « Enregistrer la fin du bail » SHALL record the end and notice dates and the items
ticked as handed back, and « Préparer l’e-mail » SHALL save a draft with the protocol attached. A
parking space or a cellar rented on its own SHALL cite the Code civil, not the 1989 law, and its
deposit statement SHALL have no legal deadline nor late-return increase.

**Verified by:**
- `tests/test_exit_agreement.py::test_protocol_prorates_the_last_month_and_returns_the_deposit`
- `tests/test_exit_agreement.py::test_untick_an_item_amounts_typed_and_tenant_still_owing`
- `tests/test_exit_agreement.py::test_deposit_of_a_parking_has_no_1989_deadline`
- `tests/test_exit_agreement.py::test_protocol_page_pdf_and_recording_the_end`

### TEN-040 Retention

**Statement.** Former tenants whose lease ended more than `PRIVACY_RETENTION_YEARS` ago SHALL be
listed for anonymization. Anonymizing SHALL remove names and contact details but SHALL keep the
accounting amounts (rents, receipts, expenses).

**Verified by:**
- `tests/test_privacy.py::test_expired_tenants_are_anonymized_but_accounting_stays`

### TEN-041 Right of access

**Statement.** The « Données personnelles » page SHALL export everything known about a person.

**Verified by:**
- `tests/test_privacy.py::test_privacy_page_and_person_export`

## Tenant portal

### TEN-050 Portal links

**Statement.** A landlord MAY create a private link for a tenant. Only a hash of the token SHALL be
stored. Creating a new link SHALL invalidate the previous one; the link SHALL stop working when it
is revoked or some time after the lease ends.

**Verified by:**
- `tests/test_portal.py::test_link_lifecycle`

### TEN-051 Portal pages

**Statement.** The portal (`/locataire/<token>`) SHALL work without signing in, even when sign-in
is on. It SHALL show the tenant's lease, the landlord's contact details and the paid months; it
SHALL serve receipts of paid months only (404 otherwise); it SHALL let the tenant report a problem,
which creates a task for the landlord (empty reports refused). A wrong token SHALL answer 404 and
the link SHALL open nothing else in the application.

**Verified by:**
- `tests/test_portal.py::test_portal_pages_work_without_signing_in`

### TEN-054 Files after the signing as a zip, compressed

**Statement.** « Envoi après la signature » SHALL download the ticked files (signed lease, deeds,
annexes, printed inventory and charges list, other documents) as one zip file, without size
limit and without any recipient. « Compresser les documents » SHALL make each PDF and picture
lighter first (pictures at most 1654 pixels on their longest side, re-encoded as JPEG), keeping a
file as it is when it would not be lighter or cannot be read. « Joindre un seul fichier zip à
l’e-mail » SHALL attach one zip instead of one file per document, the message listing what it
holds; the 20 MB limit SHALL apply to what is attached once compressed and packed. Both choices
SHALL be kept for the next time. Nothing is stored on the server.

**Verified by:**
- `tests/test_lease_bundle.py::test_files_after_signing_downloaded_or_sent_as_a_zip_and_compressed`

