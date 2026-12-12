# 09 — Contacts and communications

Scope: the contact book, links between contacts and properties, documents and applications,
interactions imported from Gmail (IMAP) and phone call logs, the timeline, outgoing e-mail (SMTP).

## Contacts

### CON-001 Contact pages

**Statement.** The contacts pages SHALL list the user's contacts with their roles on properties
and, for each property, the contacts of all its members and the emergency numbers. The list and
detail pages SHALL use a number of queries that does not grow with the number of documents.
The list SHALL show one dense line per contact (name, roles, phone and e-mail, last exchange),
stacked on phones, and counts SHALL use French plurals rather than « (s) ».

**Verified by:**
- `tests/test_contacts.py::test_contacts_pages_show_member_contacts_and_emergency_numbers`
- `tests/test_contacts.py::test_plural_filter_follows_french_rules`
- `tests/test_contacts.py::test_contact_list_and_detail_query_counts_do_not_scale_with_documents`

### CON-002 Links to documents, folders, applications and leases

**Statement.** A contact MAY be linked to documents (with a role such as issuer or recipient), in bulk
to a folder's documents, to a loan application and to a lease, using contact pickers on those pages.

**Verified by:**
- `tests/test_contacts.py::test_folder_bulk_link_and_application_and_tenant_contact_references`
- `tests/test_contacts.py::test_document_person_panel_and_tenant_application_contact_pickers`

### CON-003 Contact suggestions from documents

**Statement.** People found in documents SHALL be matched to existing contacts by e-mail first, then
phone, then normalized name or alias. A suggestion rejected by the user SHALL stay rejected after a
new scan.

**Verified by:**
- `tests/test_contacts.py::test_candidate_matching_prioritizes_email_phone_then_normalized_alias`
- `tests/test_contacts.py::test_rejected_suggestion_stays_rejected_after_rescan`

### CON-004 Merging contacts

**Statement.** Merging two contacts SHALL move every reference (documents, properties, e-mails,
phones, interactions) to the kept contact without duplicates.

**Verified by:**
- `tests/test_contacts.py::test_merge_moves_references_and_deduplicates_nullable_document_roles`
- `tests/test_interactions.py::test_merge_moves_points_and_interactions_without_duplicates`

### CON-005 Several e-mails and phones

**Statement.** A contact MAY have several e-mail addresses and phones, one of each being the main
one; the main values SHALL stay in sync with the contact card. Editing a phone SHALL keep its
position and main flag.

**Verified by:**
- `tests/test_interactions.py::test_multiple_emails_and_phones_keep_primary_in_sync`
- `tests/test_multi_user.py::test_phone_edit_keeps_position_and_primary`

### CON-006 Phone numbers and e-mail matching

**Statement.** Phone numbers SHALL be normalized (French national and international spellings are
equal, E.164 output); withheld numbers SHALL be kept apart. E-mail matching SHALL ignore case.

**Verified by:**
- `tests/test_interactions.py::test_french_phone_variants_are_equal`
- `tests/test_interactions.py::test_international_fallback_and_withheld_numbers`
- `tests/test_interactions.py::test_email_matching_is_case_insensitive`
- `tests/test_multi_user.py::test_normalize_phone_accepts_common_spellings`

### CON-007 Deleting a contact

**Statement.** A contact SHALL be deletable by its owner, together with its e-mails, phones, roles
and interactions; leases SHALL keep the tenant's name and amounts. Deletion SHALL be refused while
the contact is the tenant of a lease in progress (no end date, or an end date not yet past) or still
holds a current tenant role. Ending a lease SHALL turn the « locataire » role into « ancien
locataire ».

**Verified by:**
- `tests/test_contact_delete.py::test_tenant_with_a_lease_in_progress_cannot_be_deleted`
- `tests/test_contact_delete.py::test_former_tenant_is_deleted_and_the_lease_is_kept`
- `tests/test_contact_delete.py::test_role_without_ended_lease_blocks_and_other_users_cannot_delete`

### CON-008 A temporary contact for each candidate

**Statement.** Adding a rental candidate SHALL give them a contact of the user who adds them, with
their e-mail and phone and the « Candidat » role on the property, so that Gmail synchronisation,
calls and notes reach « Échanges »; editing the candidate SHALL update it. When the user already
has a contact with that e-mail address, that contact SHALL be used and never deleted with the
candidate. A contact created for a candidate SHALL be marked temporary and deleted, with its
exchanges, when the candidate is deleted (by hand or three months after a refusal), unless the
candidate became the tenant: it is then kept as the tenant's contact. The user MAY keep a
temporary contact. Candidates recorded earlier SHALL get their contact when the candidates page is
opened by a user who may edit, and temporary contacts left without a candidate (property deleted)
SHALL be removed.

**Verified by:**
- `tests/test_candidate_contacts.py::test_candidate_contact_follows_the_candidate_and_goes_with_them`
- `tests/test_candidate_contacts.py::test_existing_contact_is_reused_and_kept`
- `tests/test_candidate_contacts.py::test_retained_candidate_keeps_their_contact_as_tenant`
- `tests/test_candidate_contacts.py::test_older_candidates_get_a_contact_and_orphans_are_removed`

### CON-009 Guarantors become contacts with the lease

**Statement.** When a candidate becomes the tenant, each of their guarantors SHALL become a lasting
contact of the user, with their e-mail, phone, a note naming the tenant (and the relation given)
and the « Garant » role on the property from the start of the lease; the guarantee of the lease
SHALL link to that contact. When the user already has a contact with the guarantor's e-mail
address, that contact SHALL be used instead of a new one. The « Garant » role SHALL end with the
lease (its end date, typed or set by the keys returned), reading « Ancien garant » afterwards, or
with the last of the leases the contact guarantees on the property; removing the end date SHALL
make it current again.

**Verified by:**
- `tests/test_candidate_contacts.py::test_retained_candidate_guarantors_become_contacts`
- `tests/test_candidate_contacts.py::test_guarantor_role_ends_with_the_lease`

### CON-010 Adding a lease's guarantors to the contacts

**Statement.** A guarantor (caution solidaire) of a lease that is not a contact yet SHALL offer
« Ajouter aux contacts », and a lease with several such guarantors SHALL offer to add them all at
once. A guarantor added by hand SHALL be added to the contacts too, unless the user unticks it.
The guarantor SHALL be merged with the user's contact that has the same e-mail address, else the
same name (case ignored): its missing e-mail, phone and address SHALL be completed and a note
naming the tenant added; otherwise a contact SHALL be created. Either way the contact SHALL get the
« Garant » role on the property from the lease start and follow the lease as in CON-009. Visale and
insurances SHALL NOT become contacts.

**Verified by:**
- `tests/test_guarantees.py::test_guarantors_of_a_lease_are_added_to_contacts_and_merged`

## Interactions

### COM-001 Gmail synchronisation

**Statement.** Each user MAY add Gmail accounts (IMAP, app password). Synchronisation SHALL be
read-only, incremental and idempotent, SHALL read « All Mail » whatever the account language and the
sent folder, SHALL decode headers (RFC 2047, UTF-8, missing subject), and SHALL only keep messages
exchanged with known contacts. A password stored in the account SHALL win over an environment
variable.

**Verified by:**
- `tests/test_interactions.py::test_gmail_sync_with_fake_imap_is_read_only_and_idempotent`
- `tests/test_interactions.py::test_incremental_since_computation`
- `tests/test_interactions.py::test_gmail_all_mail_folder_is_found_whatever_the_language`
- `tests/test_interactions.py::test_sent_folder_is_read_too`
- `tests/test_interactions.py::test_header_decoding_rfc2047_utf8_and_missing_subject`
- `tests/test_multi_user.py::test_stored_app_password_wins_over_env`

### COM-002 Connection errors

**Statement.** Connection failures SHALL be explained in French (wrong password, network,
IMAP disabled). In the automatic synchronisation, a failing account SHALL NOT stop the others.

**Verified by:**
- `tests/test_interactions.py::test_check_connection_errors_are_friendly`
- `tests/test_multi_user.py::test_auto_sync_isolates_a_failing_account`

### COM-003 Attachments

**Statement.** E-mail attachments MAY be imported as documents through the library, with duplicates
reported.

**Verified by:**
- `tests/test_interactions.py::test_attachment_import_goes_through_library_and_reports_duplicates`

### COM-004 Gmail links

**Statement.** Links to an e-mail SHALL open it in the right Gmail account (search by Message-ID);
when the user has a Gmail account, `mailto:` links SHALL open Gmail's compose window.

**Verified by:**
- `tests/test_multi_user.py::test_gmail_link_uses_message_id_search_for_the_right_account`
- `tests/test_multi_user.py::test_gmail_address_turns_mailto_links_into_gmail_compose`

### COM-010 Phone call import

**Statement.** Call logs SHALL be imported from the user's calls folder in XML (call types, epoch
milliseconds, unknown attributes ignored) and CSV (header in French or English, any column order,
Tasker dumps with a comma header and semicolon rows). XML with entities SHALL be refused.

**Verified by:**
- `tests/test_interactions.py::test_call_xml_types_epoch_ms_and_unknown_attributes`
- `tests/test_interactions.py::test_xml_with_entities_is_refused`
- `tests/test_interactions.py::test_csv_and_tasker_formats`
- `tests/test_multi_user.py::test_call_csv_with_french_header_in_any_order`
- `tests/test_multi_user.py::test_tasker_file_with_comma_header_and_semicolon_rows_is_imported`

### COM-011 Call import safety

**Statement.** The import SHALL be idempotent; calls with unknown numbers SHALL leave no trace. A file
SHALL be deleted only after a successful import. The calls folder SHALL be validated (exists, not
inside the data or library folders). Calls and the timeline SHALL need no network access.

**Verified by:**
- `tests/test_interactions.py::test_import_is_idempotent_and_unmatched_numbers_leave_no_trace`
- `tests/test_interactions.py::test_directory_import_deletes_only_after_success`
- `tests/test_multi_user.py::test_call_directory_validation`
- `tests/test_interactions.py::test_no_network_access_for_calls_and_timeline`

### COM-012 Call features follow the setting

**Statement.** Without a calls folder, call features SHALL be hidden and noting a call SHALL be
refused; with one, they SHALL be shown.

**Verified by:**
- `tests/test_multi_user.py::test_call_ui_hidden_without_folder_and_shown_with_one`
- `tests/test_multi_user.py::test_call_cannot_be_noted_while_call_features_are_hidden`

### COM-020 Manual interactions

**Statement.** Users MAY note an interaction by hand and edit it; the contact SHALL show the date of
the last contact.

**Verified by:**
- `tests/test_interactions.py::test_manual_interaction_edit_and_last_contact`

### COM-021 Visibility

**Statement.** A user SHALL NOT see interactions of contacts outside their properties, nor
interactions attached to a property they cannot access.

**Verified by:**
- `tests/test_interactions.py::test_user_never_sees_interactions_of_contacts_outside_their_properties`
- `tests/test_interactions.py::test_interaction_on_a_hidden_property_is_not_listed`

### COM-022 Timeline

**Statement.** The property timeline SHALL merge interactions, documents, events and the activity
log, and SHALL be built with a constant number of queries.

**Verified by:**
- `tests/test_interactions.py::test_timeline_and_property_block_use_a_constant_number_of_queries`
- `tests/test_multi_user.py::test_property_timeline_merges_sources_with_constant_queries`

## Outgoing e-mail

### COM-030 Sending as the user

**Statement.** E-mails (receipts, notices, reminders, candidate messages) SHALL be sent over SMTP with
the user's own account; the SMTP server SHALL be derived from the IMAP host (port 465) or given as
`host[:port]` and validated. Attachments SHALL be included. A missing account or recipient address
SHALL be explained.

**Verified by:**
- `tests/test_mailer.py::test_smtp_server_is_derived_from_imap_or_given`
- `tests/test_mailer.py::test_send_as_user_builds_and_sends_with_attachments`
- `tests/test_mailer.py::test_send_as_user_explains_missing_account_or_address`

### CON-011 Documents of a search linked at once

**Statement.** On a contact page, « Lier en une fois les documents d'une recherche » SHALL take the
search of the page of all documents (property, folder with its subfolders, words, category, tag,
name, file type, date range) and link every document it finds, on every page (2,000 at most),
confirmed, with the chosen role, and link the contact to each property of those documents. A
search without any criterion SHALL be refused, and a folder or property of someone else SHALL not
be searched. « Voir ces documents » SHALL open the page of all documents with the same search.

**Verified by:**
- `tests/test_contacts.py::test_documents_of_a_search_linked_at_once_from_the_contact`

### CON-012 Saved searches link the documents added later

**Statement.** « Garder cette recherche » SHALL save the search on the contact, for the user who
made it (several per contact, 20 at most, the same search kept once), with its role. Each
document added (upload, library scan) or changed (edit, applied suggestion, move, tag) that a saved
search finds SHALL be linked to the contact, and the contact to its property; checking SHALL cost
one query for the searches and one per search, and SHALL never stop the upload or the change. The
contact page SHALL list the saved searches in words, each with a link to see its documents and
« Ne plus lier », which keeps the links already made. Merging contacts SHALL keep the searches.

**Verified by:**
- `tests/test_contacts.py::test_saved_search_links_the_documents_added_or_changed_later`

### CON-013 Gender of a contact

**Statement.** A contact SHALL have a gender: Femme, Homme, Autre or Non renseigné (the default),
set on its form and in the JSON import and export. The letters, the rent e-mails, the rent
revision letter, the lease and the surety deed SHALL address a tenant, candidate or guarantor
through their contact: « Madame Martin », « Bonjour Madame Martin, », « Madame, » and « née » for a
woman, « Monsieur », « Monsieur, » and « né » for a man, and « Madame, Monsieur, », the name alone and
« né(e) » when the gender is other or not known, or when a letter goes to several tenants. Your
own texts SHALL take the variables `{civilité}`, `{nom_civilité}` and `{genre}`.

**Verified by:**
- `tests/test_civility.py::test_gender_labels_and_agreement`
- `tests/test_civility.py::test_contact_gender_addresses_letters_and_e_mails`

### CON-014 Tenants and guarantors follow their contact card

**Statement.** The contact card SHALL be the reference for the people of a lease. An edit of a
contact SHALL reach the leases' guarantors linked to it (name, e-mail, phone, address), the
tenants linked to it (e-mail, phone, and the name when it showed the old one) and its candidates.
An edit of a guarantor on « Locataires et historique » SHALL reach its contact (name, e-mail,
phone, address; the previous e-mail and phone kept as secondary values), and an edit of a tenant
SHALL reach its contact (e-mail, phone, and the name when the contact showed the old one); the
other copies of that contact SHALL follow. Saving a contact SHALL link the guarantors left without
a contact on the properties where it is a guarantor, by name or e-mail. Only the user's own
contacts SHALL be changed.

**Verified by:**
- `tests/test_guarantees.py::test_guarantor_and_tenant_follow_their_contact_card_both_ways`

