import os
import tempfile

# Tests never touch a real data folder: the app's settings are read from these variables when
# app.config is first imported, so they are set before any test module imports the app.
_TEST_DATA = tempfile.mkdtemp(prefix="gestion-tests-")
os.environ["APP_DATA_DIR"] = os.path.join(_TEST_DATA, "data")
os.environ["APP_BACKUP_DIR"] = os.path.join(_TEST_DATA, "backups")
for _name in ("APP_LIBRARY_DIR", "DATABASE_URL"):
    os.environ.pop(_name, None)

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


@pytest.fixture
def client_for(session):
    """TestClient on the whole app (no background workers), logged in as ``user``."""
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app

    def override():
        yield session

    app.dependency_overrides[get_session] = override

    from app.middleware import reset_rate_limits

    def make(user=None):
        reset_rate_limits()
        client = TestClient(app)
        if user is not None:
            client.cookies.set("current_user_id", str(user.id))
        return client

    yield make
    app.dependency_overrides.clear()
