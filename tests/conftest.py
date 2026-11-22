"""Test setup: every test run uses its own throw-away SQLite database.

DATABASE_URL is set before any app module is imported, so tests never touch the real
database (also when they run inside the Docker container).
"""

import os
import tempfile
from pathlib import Path

_TEST_DB = Path(tempfile.mkdtemp(prefix="chess-tests-")) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database_schema():
    import app.models  # noqa: F401 — registers every table
    from app.database import Base, engine

    Base.metadata.create_all(engine)
    yield
    engine.dispose()
