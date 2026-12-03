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


MIGRATIONS = [
    (1, _migration_add_folder_columns),
    (2, _migration_add_contact_references),
    (3, _migration_add_property_furnished),
    (4, _migration_add_listings),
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
