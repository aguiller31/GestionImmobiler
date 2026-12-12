from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session, SQLModel

from app.config import settings
from app import models  # noqa: F401


def _fold(value):
    from app.services.text import normalize  # noqa: PLC0415

    return normalize(value) if isinstance(value, str) else ""


def create_db_engine(database_path: str, *, echo: bool = False) -> Engine:
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        echo=echo,
        hide_parameters=echo,
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragmas(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()
        # fold(text): lower case, accents and dashes removed (services/text.normalize), so that
        # searches find « Électricité » with « electricite ».
        connection.create_function("fold", 1, _fold, deterministic=True)

    return engine


engine = create_db_engine(str(settings.database_path), echo=settings.sql_echo)


def _migration_add_folder_columns(connection) -> None:
    columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(documents)")
    }
    if "folder_id" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE documents ADD COLUMN folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL"
        )
    if "is_sensitive" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE documents ADD COLUMN is_sensitive BOOLEAN NOT NULL DEFAULT 0"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_documents_folder_id ON documents (folder_id)"
    )


def _migration_add_contact_references(connection) -> None:
    tenant_columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(tenants)")
    }
    if "contact_id" not in tenant_columns:
        connection.exec_driver_sql(
            "ALTER TABLE tenants ADD COLUMN contact_id INTEGER "
            "REFERENCES contacts(id) ON DELETE SET NULL"
        )
    application_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            "PRAGMA table_info(loan_applications)"
        )
    }
    if "bank_contact_id" not in application_columns:
        connection.exec_driver_sql(
            "ALTER TABLE loan_applications ADD COLUMN bank_contact_id INTEGER "
            "REFERENCES contacts(id) ON DELETE SET NULL"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_tenants_contact_id ON tenants (contact_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_loan_applications_bank_contact_id "
        "ON loan_applications (bank_contact_id)"
    )


def _migration_add_property_furnished(connection) -> None:
    columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(properties)")
    }
    if "is_furnished" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE properties ADD COLUMN is_furnished BOOLEAN"
        )


def _migration_add_listings(connection) -> None:
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_listing_publications_listing_id "
        "ON listing_publications (listing_id)"
    )


def _migration_add_library_paths(connection) -> None:
    from app.config import settings
    from app.services.library import unique_path

    def add_column(table: str, column: str, definition: str) -> None:
        columns = {
            row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")
        }
        if column not in columns:
            connection.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )

    add_column("properties", "library_dir", "VARCHAR(120)")
    add_column("documents", "rel_path", "VARCHAR(1000)")
    add_column("documents", "file_status", "VARCHAR(16) NOT NULL DEFAULT 'ok'")
    add_column("documents", "mtime_ns", "INTEGER")
    add_column("documents", "trashed_at", "DATETIME")
    add_column("documents", "trash_rel_path", "VARCHAR(1000)")
    add_column("photos", "rel_path", "VARCHAR(1000)")
    add_column("photos", "original_name", "VARCHAR(255) NOT NULL DEFAULT ''")
    add_column("photos", "file_status", "VARCHAR(16) NOT NULL DEFAULT 'ok'")
    add_column("photos", "size_bytes", "INTEGER NOT NULL DEFAULT 0")
    add_column("photos", "mtime_ns", "INTEGER")
    add_column("photos", "trashed_at", "DATETIME")
    add_column("photos", "trash_rel_path", "VARCHAR(1000)")
    add_column("folders", "depth_exceeded", "BOOLEAN NOT NULL DEFAULT 0")

    existing_names: set[str] = set()
    from app.services.text import normalize

    properties = connection.exec_driver_sql(
        "SELECT id, name, library_dir FROM properties ORDER BY id"
    ).all()
    for property_id, name, library_dir in properties:
        if library_dir:
            existing_names.add(normalize(library_dir))
            continue
        candidate = unique_path(settings.library_path, str(name)).name
        while normalize(candidate) in existing_names:
            candidate = unique_path(
                settings.library_path, f"{candidate} ({property_id})"
            ).name
        connection.exec_driver_sql(
            "UPDATE properties SET library_dir = ? WHERE id = ?",
            (candidate, property_id),
        )
        existing_names.add(normalize(candidate))

    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_rel_path "
        "ON documents (rel_path) WHERE rel_path IS NOT NULL"
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_photos_rel_path "
        "ON photos (rel_path) WHERE rel_path IS NOT NULL"
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_properties_library_dir "
        "ON properties (library_dir) WHERE library_dir IS NOT NULL"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_documents_trashed_at "
        "ON documents (trashed_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_photos_trashed_at "
        "ON photos (trashed_at)"
    )


def _migration_add_interactions(connection) -> None:
    """Move Contact.email/phone into the multi-value tables (tables themselves
    are created by create_all before migrations run)."""
    from app.services.contact_points import normalize_email, normalize_phone

    for contact_id, email in connection.exec_driver_sql(
        "SELECT id, email FROM contacts WHERE email IS NOT NULL AND email <> ''"
    ).all():
        email_norm = normalize_email(email)
        if email_norm:
            connection.exec_driver_sql(
                "INSERT OR IGNORE INTO contact_emails (contact_id, email, email_norm) "
                "VALUES (?, ?, ?)",
                (contact_id, email.strip(), email_norm),
            )
    for contact_id, phone in connection.exec_driver_sql(
        "SELECT id, phone FROM contacts WHERE phone IS NOT NULL AND phone <> ''"
    ).all():
        phone_norm = normalize_phone(phone)
        if phone_norm:
            connection.exec_driver_sql(
                "INSERT OR IGNORE INTO contact_phones (contact_id, phone, phone_norm) "
                "VALUES (?, ?, ?)",
                (contact_id, phone.strip(), phone_norm),
            )


def _add_column(connection, table: str, column: str, definition: str) -> None:
    columns = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
    if column not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migration_multi_user(connection) -> None:
    """Private contacts, per-user Gmail accounts and phone-calls folder, activity log."""
    import os

    from app.services.contact_points import normalize_phone

    _add_column(connection, "users", "call_import_dir", "VARCHAR(500)")
    _add_column(
        connection, "contacts", "user_id",
        "INTEGER REFERENCES users(id) ON DELETE CASCADE",
    )
    _add_column(connection, "mail_accounts", "app_password", "VARCHAR(200)")
    _add_column(connection, "mail_accounts", "auto_sync", "BOOLEAN NOT NULL DEFAULT 1")
    _add_column(connection, "mail_accounts", "last_error", "VARCHAR(500)")
    _add_column(connection, "mail_accounts", "last_error_at", "DATETIME")
    _add_column(
        connection, "interactions", "mail_account_id",
        "INTEGER REFERENCES mail_accounts(id) ON DELETE SET NULL",
    )
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_contacts_user_id ON contacts (user_id)")

    # Contact owner: its creator, else an owner (then any member) of a linked
    # property, else the first user. Contacts become private from now on.
    connection.exec_driver_sql("UPDATE contacts SET user_id = created_by WHERE user_id IS NULL")
    connection.exec_driver_sql(
        """
        UPDATE contacts SET user_id = (
            SELECT pm.user_id FROM contact_properties cp
            JOIN property_members pm ON pm.property_id = cp.property_id
            WHERE cp.contact_id = contacts.id
            ORDER BY CASE pm.role WHEN 'owner' THEN 0 ELSE 1 END, pm.user_id
            LIMIT 1
        ) WHERE user_id IS NULL
        """
    )
    connection.exec_driver_sql(
        "UPDATE contacts SET user_id = (SELECT MIN(id) FROM users) WHERE user_id IS NULL"
    )

    # Re-normalize phone numbers with the more tolerant normalizer.
    rows = connection.exec_driver_sql(
        "SELECT id, contact_id, phone, phone_norm FROM contact_phones ORDER BY id"
    ).all()
    seen = {(contact_id, norm) for _, contact_id, _, norm in rows}
    for row_id, contact_id, phone, old_norm in rows:
        new_norm = normalize_phone(phone)
        if not new_norm or new_norm == old_norm:
            continue
        if (contact_id, new_norm) in seen:
            connection.exec_driver_sql("DELETE FROM contact_phones WHERE id = ?", (row_id,))
        else:
            connection.exec_driver_sql(
                "UPDATE contact_phones SET phone_norm = ? WHERE id = ?", (new_norm, row_id)
            )
            seen.add((contact_id, new_norm))

    # The former global CALL_IMPORT_DIR becomes the first user's own folder.
    legacy_dir = os.getenv("CALL_IMPORT_DIR", "").strip()
    if legacy_dir:
        connection.exec_driver_sql(
            "UPDATE users SET call_import_dir = ? WHERE id = (SELECT MIN(id) FROM users) "
            "AND (call_import_dir IS NULL OR call_import_dir = '')",
            (legacy_dir,),
        )

    # Timeline history: existing uploads become activity entries.
    document_columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(documents)")
    }
    if not {"property_id", "uploaded_by", "uploaded_at", "display_name", "trashed_at"} <= document_columns:
        return
    connection.exec_driver_sql(
        """
        INSERT INTO activity_log (property_id, user_id, occurred_at, action, label, target_type, target_id)
        SELECT property_id, uploaded_by, uploaded_at, 'document_upload',
               'Document ajouté : ' || display_name, 'document', id
        FROM documents WHERE trashed_at IS NULL
        """
    )


def _migration_rent_tracking(connection) -> None:
    """Monthly rent due day per tenant; the rent_payments table comes from create_all.
    Existing tenants keep rent_due_day NULL (no tracking) until it is set."""
    _add_column(connection, "tenants", "rent_due_day", "INTEGER")
    _add_column(connection, "tenants", "rent_tracking_since", "DATE")


def _migration_landlord_tools(connection) -> None:
    """Receipts, rent revisions, expenses and tasks. New tables come from
    create_all; existing paid months keep NULL amounts (the lease amounts are
    used for them)."""
    _add_column(connection, "rent_payments", "rent_cents", "INTEGER")
    _add_column(connection, "rent_payments", "charges_cents", "INTEGER")
    _add_column(connection, "tenants", "last_rent_revision", "DATE")
    _add_column(connection, "users", "postal_address", "VARCHAR(300)")


def _migration_partial_payments(connection) -> None:
    """Amount received per month (partial payments); the charge_settlements
    table comes from create_all. Months already paid with recorded amounts are
    marked as fully received."""
    _add_column(connection, "rent_payments", "received_cents", "INTEGER")
    connection.exec_driver_sql(
        "UPDATE rent_payments SET received_cents = rent_cents + charges_cents "
        "WHERE is_paid = 1 AND received_cents IS NULL "
        "AND rent_cents IS NOT NULL AND charges_cents IS NOT NULL"
    )


def _migration_calendar_insecure_tls(connection) -> None:
    """Per-account opt-in to accept self-signed certificates (Nextcloud)."""
    _add_column(connection, "calendar_accounts", "allow_insecure_tls", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_revision_skip(connection) -> None:
    """Annual rent revision the landlord chose to skip."""
    _add_column(connection, "tenants", "revision_skipped_on", "DATE")


def _migration_expense_company(connection) -> None:
    """Company, company address and free notes on expenses."""
    _add_column(connection, "expenses", "company", "VARCHAR(200)")
    _add_column(connection, "expenses", "company_address", "VARCHAR(300)")
    _add_column(connection, "expenses", "notes", "TEXT")


def _migration_imported_contact_points(connection) -> None:
    """Contacts created by the JSON import had Contact.email/phone but no rows in
    the multi-value tables, so « Coordonnées » showed nothing: copy them again."""
    _migration_add_interactions(connection)


def _migration_sign_in(connection) -> None:
    """Optional password and authenticator secret per user; sessions come from create_all."""
    _add_column(connection, "users", "password_hash", "VARCHAR(300)")
    _add_column(connection, "users", "totp_secret", "VARCHAR(64)")


def _migration_smtp_host(connection) -> None:
    """Optional sending server per mail account (empty: derived from the IMAP server)."""
    _add_column(connection, "mail_accounts", "smtp_host", "VARCHAR(255)")


def _migration_rent_mail(connection) -> None:
    """Automatic e-mails per lease; the rent_mailings table comes from create_all."""
    _add_column(connection, "tenants", "auto_notice", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(connection, "tenants", "auto_receipt", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_deposit_return(connection) -> None:
    _add_column(connection, "tenants", "deposit_deductions", "TEXT")
    _add_column(connection, "tenants", "deposit_conform", "BOOLEAN NOT NULL DEFAULT 1")
    _add_column(connection, "tenants", "deposit_keys_returned", "DATE")
    _add_column(connection, "tenants", "deposit_returned_on", "DATE")


def _migration_user_profile(connection) -> None:
    for column in ("first_name", "last_name", "phone", "email"):
        _add_column(connection, "users", column, "VARCHAR")


def _migration_rent_control(connection) -> None:
    for column in ("rent_reference_cents", "rent_reference_max_cents"):
        _add_column(connection, "properties", column, "INTEGER")


def _migration_loan_schedule(connection) -> None:
    _add_column(connection, "loan_applications", "first_payment_on", "DATE")


def _migration_tenant_portal(connection) -> None:
    _add_column(connection, "tenants", "portal_token_hash", "VARCHAR(64)")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_tenants_portal_token_hash ON tenants (portal_token_hash)"
    )


def _migration_entities(connection) -> None:
    _add_column(connection, "properties", "entity_id", "INTEGER REFERENCES entities(id) ON DELETE SET NULL")


def _migration_candidate_docs(connection) -> None:
    _add_column(connection, "users", "candidate_docs_tenant", "TEXT")
    _add_column(connection, "users", "candidate_docs_guarantor", "TEXT")


def _migration_revision_date(connection) -> None:
    _add_column(connection, "tenants", "revision_date", "DATE")


def _migration_former_roles(connection) -> None:
    _add_column(connection, "contact_properties", "former", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_candidate_occupation(connection) -> None:
    _add_column(connection, "candidates", "occupation", "VARCHAR(12)")


def _migration_property_enclosed(connection) -> None:
    _add_column(connection, "properties", "enclosed", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_revision_letter(connection) -> None:
    _add_column(connection, "rent_revisions", "irl_quarter", "INTEGER")
    _add_column(connection, "rent_revisions", "irl_year", "INTEGER")
    _add_column(connection, "rent_revisions", "charges_cents", "INTEGER")


def _migration_diagnostic_document(connection) -> None:
    _add_column(connection, "diagnostics", "document_id", "INTEGER REFERENCES documents(id) ON DELETE SET NULL")


def _migration_expense_contract(connection) -> None:
    _add_column(connection, "expenses", "contract_id", "INTEGER REFERENCES property_contracts(id) ON DELETE SET NULL")


def _migration_loan_details(connection) -> None:
    _add_column(connection, "loan_applications", "insurance_rate_mpct", "INTEGER")
    _add_column(connection, "loan_applications", "insurance_on_remaining", "BOOLEAN NOT NULL DEFAULT 1")
    _add_column(connection, "loan_applications", "disbursed_on", "DATE")
    _add_column(connection, "loan_applications", "fees_cents", "INTEGER")


def _migration_lease_from_candidate(connection) -> None:
    # The lease form's values (JSON), so that the draft and the lease to sign say the same thing.
    _add_column(connection, "tenants", "lease_options", "TEXT")
    _add_column(connection, "candidates", "tenant_id", "INTEGER REFERENCES tenants(id) ON DELETE SET NULL")


def _migration_candidate_contacts(connection) -> None:
    # Each candidate gets a contact (temporary until they become a tenant), and letters can be
    # written to any contact.
    _add_column(connection, "contacts", "temporary", "BOOLEAN NOT NULL DEFAULT 0")
    _add_column(connection, "candidates", "contact_id", "INTEGER REFERENCES contacts(id) ON DELETE SET NULL")
    _add_column(connection, "letters", "contact_id", "INTEGER REFERENCES contacts(id) ON DELETE CASCADE")


def _migration_carddav(connection) -> None:
    # Contacts sent to the user's Nextcloud address book.
    _add_column(connection, "calendar_accounts", "contacts_addressbook", "VARCHAR(100)")
    _add_column(connection, "calendar_accounts", "contacts_href", "VARCHAR(1000)")
    _add_column(connection, "contacts", "carddav_sent_at", "DATETIME")


def _migration_letter_other_recipient(connection) -> None:
    # A letter's recipient typed by hand (« Autre »).
    _add_column(connection, "letters", "other_name", "VARCHAR(200)")
    _add_column(connection, "letters", "other_address", "TEXT")
    _add_column(connection, "letters", "other_email", "VARCHAR(254)")


def _migration_weekly_digest(connection) -> None:
    # Weekly e-mail summary, chosen by each user.
    _add_column(connection, "users", "weekly_digest", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_candidate_reply_days(connection) -> None:
    # Agenda reminder to answer the candidates (services/agenda.py), after 7 days by default.
    _add_column(connection, "users", "candidate_reply_days", "INTEGER NOT NULL DEFAULT 7")


def _migration_property_lease_details(connection) -> None:
    # The home's description for its leases moves from each lease to the property: start from the
    # most recent lease that has one.
    import json

    from app.services.lease_doc import PROPERTY_FIELDS

    _add_column(connection, "properties", "lease_details", "TEXT")
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(tenants)").fetchall()}
    if not {"property_id", "lease_options", "lease_start"} <= columns:
        return  # a very old schema: nothing typed in a lease yet
    rows = connection.exec_driver_sql(
        "SELECT property_id, lease_options FROM tenants WHERE lease_options IS NOT NULL "
        "ORDER BY lease_start, id"
    ).fetchall()
    latest: dict[int, dict] = {}
    for property_id, raw in rows:
        try:
            options = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(options, dict):
            continue
        values = {key: options[key] for key in PROPERTY_FIELDS if isinstance(options.get(key), str) and options[key]}
        picks = {key: value for key, value in (options.get("picks") or {}).items() if key in PROPERTY_FIELDS}
        if values or picks:
            latest[property_id] = {**values, "picks": picks}
    for property_id, details in latest.items():
        connection.exec_driver_sql(
            "UPDATE properties SET lease_details = ? WHERE id = ? AND lease_details IS NULL",
            (json.dumps(details, ensure_ascii=False), property_id),
        )


def _migration_tenant_insurance(connection) -> None:
    # Yearly reminder of the tenant's home insurance certificate.
    _add_column(connection, "tenants", "insurance_checked_on", "DATE")


def _migration_inventory_photo_edits(connection) -> None:
    # Crop and drawing of an inventory photo, stored as numbers rather than a new image.
    _add_column(connection, "inventory_item_photos", "edits", "TEXT")


def _migration_first_payment_deposit(connection) -> None:
    # The first month of a lease is paid at signing with the security deposit.
    _add_column(connection, "rent_payments", "deposit_cents", "INTEGER")


def _migration_guarantor_contacts(connection) -> None:
    # A guarantor taken over from a candidate becomes a contact, linked to the guarantee.
    _add_column(connection, "lease_guarantees", "contact_id", "INTEGER REFERENCES contacts(id) ON DELETE SET NULL")


def _migration_event_task_details(connection) -> None:
    # Time, place and people of an event or a task, and notes on a task.
    for table, column in (("events", "start_time"), ("events", "end_time"), ("events", "location"),
                          ("events", "people"), ("tasks", "due_time"), ("tasks", "location"),
                          ("tasks", "people"), ("tasks", "notes")):
        _add_column(connection, table, column, "TEXT")



def _migration_user_template_prefs(connection) -> None:
    # Each user's changes to the lease and letter options (« Mes modèles »).
    _add_column(connection, "users", "template_prefs", "TEXT")


def _migration_default_document_date(connection) -> None:
    # A document without a date takes its import date, marked as a default (models.Document).
    _add_column(connection, "documents", "date_is_default", "BOOLEAN NOT NULL DEFAULT 0")
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(documents)")}
    if {"doc_date", "uploaded_at"} <= columns:
        connection.exec_driver_sql(
            "UPDATE documents SET doc_date = date(uploaded_at), date_is_default = 1 WHERE doc_date IS NULL"
        )


def _migration_contact_gender(connection) -> None:
    # « Madame », « Monsieur » or « Madame, Monsieur » in letters and e-mails (services/civility.py).
    _add_column(connection, "contacts", "gender", "VARCHAR(10) NOT NULL DEFAULT 'unknown'")


def _migration_deferred_settlement(connection) -> None:
    # The charges of a lease's first months regularised with the next year (services/charges.py).
    _add_column(connection, "charge_settlements", "deferred", "BOOLEAN NOT NULL DEFAULT 0")


def _migration_notary_fees(connection) -> None:
    # Notary fees of the purchase, as an amount or a percentage (services/properties.py).
    _add_column(connection, "properties", "notary_fees_cents", "INTEGER")
    _add_column(connection, "properties", "notary_fees_bp", "INTEGER")


def _migration_expense_deductible(connection) -> None:
    # Deductible share of an expense, typed or automatic (services/deductibility.py).
    _add_column(connection, "expenses", "deductible_bp", "INTEGER")



def _migration_user_has_signature(connection) -> None:
    # Whether a signature image is saved, read on every page (services/signature.py).
    _add_column(connection, "users", "has_signature", "BOOLEAN NOT NULL DEFAULT 0")
    if connection.exec_driver_sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'user_signatures'").first():
        connection.exec_driver_sql(
            "UPDATE users SET has_signature = 1 WHERE id IN (SELECT user_id FROM user_signatures)")

MIGRATIONS = [
    (1, _migration_add_folder_columns),
    (2, _migration_add_contact_references),
    (3, _migration_add_property_furnished),
    (4, _migration_add_listings),
    (5, _migration_add_library_paths),
    (6, _migration_add_interactions),
    (7, _migration_multi_user),
    (8, _migration_rent_tracking),
    (9, _migration_landlord_tools),
    (10, _migration_partial_payments),
    (11, _migration_calendar_insecure_tls),
    (12, _migration_revision_skip),
    (13, _migration_expense_company),
    (14, _migration_imported_contact_points),
    (15, _migration_sign_in),
    (16, _migration_smtp_host),
    (17, _migration_rent_mail),
    (18, _migration_deposit_return),
    (19, _migration_user_profile),
    (20, _migration_rent_control),
    (21, _migration_loan_schedule),
    (22, _migration_tenant_portal),
    (23, _migration_entities),
    (24, _migration_candidate_docs),
    (25, _migration_revision_date),
    (26, _migration_former_roles),
    (27, _migration_candidate_occupation),
    (28, _migration_property_enclosed),
    (29, _migration_revision_letter),
    (30, _migration_diagnostic_document),
    (31, _migration_expense_contract),
    (32, _migration_loan_details),
    (33, _migration_lease_from_candidate),
    (34, _migration_candidate_contacts),
    (35, _migration_guarantor_contacts),
    (36, _migration_first_payment_deposit),
    (37, _migration_inventory_photo_edits),
    (38, _migration_tenant_insurance),
    (39, _migration_carddav),
    (40, _migration_letter_other_recipient),
    (41, _migration_weekly_digest),
    (42, _migration_property_lease_details),
    (43, _migration_event_task_details),
    (44, _migration_user_template_prefs),
    (45, _migration_candidate_reply_days),
    (46, _migration_default_document_date),
    (47, _migration_contact_gender),
    (48, _migration_deferred_settlement),
    (49, _migration_notary_fees),
    (50, _migration_expense_deductible),
    (51, _migration_user_has_signature),
]


def initialize_database(target_engine: Engine = engine) -> None:
    SQLModel.metadata.create_all(target_engine)
    with target_engine.begin() as connection:
        version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        for migration_version, migrate in MIGRATIONS:
            if version < migration_version:
                migrate(connection)
                connection.exec_driver_sql(
                    f"PRAGMA user_version = {migration_version}"
                )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_document_text_status "
            "ON document_text (status)"
        )


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
