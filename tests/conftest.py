import pytest
from sqlmodel import Session, SQLModel

from app.db import create_db_engine


@pytest.fixture
def database_engine(tmp_path):
    test_engine = create_db_engine(str(tmp_path / "test.sqlite3"))
    SQLModel.metadata.create_all(test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session(database_engine):
    with Session(database_engine) as database_session:
        yield database_session
