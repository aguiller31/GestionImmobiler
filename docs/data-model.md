# Data model and migrations

The schema is defined with SQLModel in `app/models.py`. SQLite runs with `foreign_keys=ON` and
the WAL journal. Tables are created by `SQLModel.metadata.create_all`; changes to existing tables
are made by ordered migrations in `app/db.py`.

## Conventions

| Kind of value | Storage | Example |
| --- | --- | --- |
| Money | `int` cents, column suffix `_cents` | `rent_cents = 52000` (520,00 €) |
| Interest rate | `int` basis points, suffix `_bp` | `rate_bp = 345` (3,45 %) |
| Fine rate | `int` thousandths of a percent, suffix `_mpct` | `insurance_rate_mpct = 190` (0,190 %) |
| Share | `int` basis points | `share_bp = 3350` (33,5 %) |
| Date | `date` (ISO in SQLite) | `lease_start = 2025-09-01` |
| Timestamp | naive UTC `datetime` from `app.timeutil.utcnow()` | `created_at` |
| Month | `YYYY-MM` text | `RentPayment.month = "2026-03"` |
| Enumerations | `str` enums in `models.py` | `PropertyKind.PARKING = "parking"` |
| Secrets given to users | SHA-256 hex only | `ApiToken.token_hash`, `Tenant.portal_token_hash` |

## Tables by domain

### Users and access

| Table | Purpose |
| --- | --- |
| `User` | A person using the app; profile (names, address, phone, e-mail), password hash, TOTP secret, calls folder. |
| `UserSession` | Signed-in devices (token hash, device, last seen). |
| `Passkey` | WebAuthn credentials (credential id, public key, sign count). |
| `UserSignature` | Scanned signature image (JPEG) printed on PDFs. |
| `PropertyMember` | User ↔ property with a role: owner, manager, viewer. |
| `ApiToken`, `Webhook` | API keys (hash) and webhook endpoints (URL, secret, last status). |
| `PushSubscription` | Web Push endpoints and keys per device. |
| `ActivityLog` | History of actions per property (timeline, webhooks). |
| `BankAccount` | A user's bank account: name, holder, IBAN, BIC, bank, default flag, RIB document of the bank (bytes). |
| `Checklist` | A user's own list of things to do and bring for one kind of appointment (JSON items). |
| `ChecklistRun` | Per user and agenda entry (its uid): the items ticked and the list chosen, if not the one guessed. |
| `TemplateShare` | A copy of parts of « Mes modèles » (JSON) sent by a user to another, until answered. |

### Properties

| Table | Purpose |
| --- | --- |
| `Property` | Name, kind (`apartment`, `parking`, `cellar`, `other`), enclosed flag, address, surface, furnished, purchase price, reference rents, parent property, entity, archived. |
| `Entity` | Landlord structure (SCI at income or corporate tax, indivision...), SIREN, address. |
| `KeyInfo` | Ordered practical information (codes, meters...). |
| `AccessItem` | Keys, badges, remotes. |
| `Event` | Dated events of a property (works, incidents...). |
| `Diagnostic` | Technical diagnostics (kind, dates, validity, DPE class, linked document). |
| `PropertyContract` | Landlord insurance and subscriptions (provider, cost, period, payer, renewal, vacancy only). |
| `MaintenanceContract` | Periodic maintenance (period, next due date, company). |
| `InsuranceClaim` | Claims (kind, dates, amounts, status). |

### Documents and photos

| Table | Purpose |
| --- | --- |
| `Document` | A file of a property: display and original names, `rel_path` in the library, SHA-256, MIME, size, category, folder, date, amount, supplier, sensitive flag, trash state. |
| `DocumentText` | Indexing status of a PDF; the text itself is in the FTS5 table `document_fts`. |
| `Folder` | Tree of folders per property, with default category, tags and sensitivity. |
| `Tag`, `DocumentTag` | Tags and their links. |
| `Photo` | Image original (`rel_path`, SHA-256), room, caption, cover flag; derivatives in `thumbs/`. |
| `ImportBatch` | JSON imports applied, with what is needed to undo them. |

### Tenancy and rent

| Table | Purpose |
| --- | --- |
| `Tenant` | A lease: tenant name and contact, rent, charges, deposit, dates, due day, tracking start, revision settings, date of the last home insurance certificate (`insurance_checked_on`, migration 38), automatic e-mails, portal token hash, deposit return. |
| `CoTenant` | Co-tenants with share and leave date. |
| `LeaseGuarantee` | Guarantees (person, Visale, GLI) with limit and end date; a guarantor's contact. |
| `RentPayment` | One row per month: paid flag, amount received, snapshot of rent and charges paid. |
| `RentRevision` | History of revisions (indices, old and new rent). |
| `RentMailing` | Notices, receipts and reminders sent, to keep automatic sending idempotent. |
| `ChargeSettlement` | Yearly recoverable charges settlement. |
| `Booking` | Short stays (dates, platform, amount, fees). |

### Money

| Table | Purpose |
| --- | --- |
| `Expense` | Date, category, label, amount, company, recoverable flag, linked document and contract. |
| `BankTransaction` | Imported bank lines and what they were recorded as. |
| `LoanApplication` | Loan application and offer: bank, amount, `rate_bp`, duration, insurance (`insurance_rate_mpct`, basis, monthly amount), fees, release and first installment dates, status. |
| `ApplicationSection`, `ChecklistItem`, `ApplicationDocument` | The application file's sections and attached documents. |
| `Task` | To-dos with optional due date and property. |

### People and communications

| Table | Purpose |
| --- | --- |
| `Contact` | Person or company, private to its owner; `temporary` when created for a rental candidate (deleted with them unless they become the tenant); `carddav_sent_at` when last sent to Nextcloud (migration 39). |
| `ContactAlias`, `ContactEmail`, `ContactPhone` | Alternative names, several e-mails and phones with a main one. |
| `ContactProperty` | Role of a contact on a property (tenant, syndic, plumber...), possibly former. |
| `DocumentContact` | Contact ↔ document with a role. |
| `Interaction`, `InteractionDocument` | E-mails, calls, visits and notes with their attachments. |
| `MailAccount` | Gmail / IMAP and SMTP settings per user. |
| `CalendarAccount`, `CalendarItem` | Nextcloud settings of a user (CalDAV, and the address book for contacts: `contacts_addressbook`, `contacts_href`, migration 39) and the items sent. |

### Inventory, inspections, letting

| Table | Purpose |
| --- | --- |
| `InventoryRoom`, `InventoryItem`, `InventoryItemPhoto` | Furnished inventory by room, with photos. `InventoryItemPhoto.edits` holds the crop and drawing of the photo for that item (JSON in fractions of the photo, `services/photo_edits.py`; migration 37). |
| `Inspection`, `InspectionRoom`, `InspectionItem`, `InspectionMeter`, `InspectionIssue`, `InspectionPhoto` | Entry and exit inspections. |
| `Listing`, `ListingPhoto`, `ListingPublication` | Rental listings and their publications. |
| `Candidate`, `CandidateGuarantor` | Candidates (with their contact), their guarantors and the documents checked. |
| `Letter` | « Courriers »: visits, documents received, acceptances, refusals, notices and free messages (to a candidate, a tenant or any contact) (options as JSON, text retouched by hand, draft or sent), their templates and the lease templates; deleted with their candidate, tenant or property. |

## Migrations

`initialize_database()` runs at start-up:

1. `create_all` creates missing tables.
2. For each `(version, function)` in `MIGRATIONS` greater than `PRAGMA user_version`, the function
   runs and `user_version` is set, all in one transaction.

| # | Migration | Change |
| --- | --- | --- |
| 1 | `add_folder_columns` | Folders on documents |
| 2 | `add_contact_references` | Contacts linked to documents, applications, leases |
| 3 | `add_property_furnished` | Furnished flag |
| 4 | `add_listings` | Listings |
| 5 | `add_library_paths` | Readable library (`rel_path`) |
| 6 | `add_interactions` | E-mails, calls, notes |
| 7 | `multi_user` | Contact owners, per-user mail accounts and calls folder, activity log, phone renormalisation |
| 8 | `rent_tracking` | Due day and tracking start |
| 9 | `landlord_tools` | Rent snapshot, revisions, expenses, tasks, landlord address |
| 10 | `partial_payments` | Amount received per month |
| 11 | `calendar_insecure_tls` | Accept a self-signed Nextcloud certificate |
| 12 | `revision_skip` | Skipped revisions |
| 13 | `expense_company` | Company, address and notes on expenses |
| 14 | `imported_contact_points` | E-mails and phones of imported contacts |
| 15 | `sign_in` | Passwords, sessions, TOTP |
| 16 | `smtp_host` | SMTP server per account |
| 17 | `rent_mail` | Automatic notices and receipts |
| 18 | `deposit_return` | Deposit return |
| 19 | `user_profile` | User profile |
| 20 | `rent_control` | Reference rents |
| 21 | `loan_schedule` | First installment date |
| 22 | `tenant_portal` | Portal token |
| 23 | `entities` | Landlord entities |
| 24 | `candidate_docs` | Candidate document lists |
| 25 | `revision_date` | Revision day in the lease |
| 26 | `former_roles` | Former contact roles |
| 27 | `candidate_occupation` | Candidate occupation and situations |
| 28 | `property_enclosed` | Enclosed parking (box) |
| 29 | `revision_letter` | Revision letter |
| 30 | `diagnostic_document` | Diagnostic ↔ document |
| 31 | `expense_contract` | Expense ↔ contract payment |
| 32 | `loan_details` | Insurance rate and basis, fees, release date |
| 33 | `lease_from_candidate` | Saved lease form (`Tenant.lease_options`), lease of a retained candidate (`Candidate.tenant_id`) |
| 34 | `candidate_contacts` | Temporary contacts (`Contact.temporary`), candidate's contact (`Candidate.contact_id`), letters to any contact (`Letter.contact_id`) |
| 35 | `guarantor_contacts` | Guarantor's contact on a lease guarantee (`LeaseGuarantee.contact_id`) |
| 36 | `first_payment_deposit` | Deposit asked with the first month of a lease (`RentPayment.deposit_cents`) |
| 37 | `inventory_photo_edits` | Crop and drawing of an item's photo (`InventoryItemPhoto.edits`) |
| 38 | `tenant_insurance` | Date the tenant's home insurance certificate was last received (`Tenant.insurance_checked_on`) |
| 39 | `carddav` | Contacts sent to Nextcloud (`CalendarAccount.contacts_addressbook`, `contacts_href`; `Contact.carddav_sent_at`) |
| 40 | `letter_other_recipient` | Recipient typed by hand on a letter (`Letter.other_name`, `other_address`, `other_email`) |
| 41 | `weekly_digest` | Weekly e-mail summary chosen by the user (`User.weekly_digest`) |
| 42 | `property_lease_details` | Home description for its leases on the property (`Property.lease_details`), copied from the latest lease |
| 43 | `event_task_details` | Time, place and people of events and tasks |
| 44 | `user_template_prefs` | « Mes modèles » of each user (`User.template_prefs`) |
| 45 | `candidate_reply_days` | Days before the agenda reminds to answer a candidate (`User.candidate_reply_days`, 7 by default) |

### Writing a migration

1. Add the field to the model in `models.py` (new tables need nothing else).
2. Add `_migration_<name>(connection)` in `db.py` using `_add_column(connection, table, column,
   definition)`, which does nothing when the column exists. Copy legacy data in the same function
   when a column replaces another.
3. Append `(next number, _migration_<name>)` to `MIGRATIONS`. Never renumber or edit a released
   migration.
4. Test it on a database created by the previous release (see
   `tests/test_folders.py::test_user_version_migration_adds_folder_contact_and_inventory_columns`).
5. Mention it in `CHANGELOG.md`: users must back up before upgrading.

Migrations only add tables and columns: rolling back means restoring a backup.
