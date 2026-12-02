from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session, SQLModel

from app.config import settings
from app import models  # noqa: F401


def create_db_engine(database_path: str) -> Engine:
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragmas(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    return engine


engine = create_db_engine(str(settings.database_path))


def initialize_database(target_engine: Engine = engine) -> None:
    SQLModel.metadata.create_all(target_engine)


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
