from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session, SQLModel

from app.config import settings
from app import models  # noqa: F401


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


MIGRATIONS = [
    (1, _migration_add_folder_columns),
    (2, _migration_add_contact_references),
    (3, _migration_add_property_furnished),
    (4, _migration_add_listings),
    (5, _migration_add_library_paths),
    (6, _migration_add_interactions),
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
