"""Test setup: every test run uses its own throw-away SQLite database.

DATABASE_URL is set before any app module is imported, so tests never touch the real
database (also when they run inside the Docker container).
"""

import os
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="chess-tests-"))
_TEST_DB = _TEST_DIR / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["DATA_DIR"] = str(_TEST_DIR / "data")  # uploaded test engines go here
os.environ["PLATFORM_LOOKUP"] = "false"  # tests never call Lichess / Chess.com

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database_schema():
    import app.models  # noqa: F401 — registers every table
    from app.database import Base, engine

    Base.metadata.create_all(engine)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _fresh_login_limits():
    """Failed logins in one test never lock logins in another."""
    from app.services.login_limit import limiter

    limiter.clear()
    yield
    limiter.clear()
