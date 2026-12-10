"""On a public server the first admin is made by scripts/create_user.py, not on the website."""

import itertools

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import Role
from app.services import auth
from scripts import create_user

_n = itertools.count()


@pytest.fixture
def new_server(monkeypatch):
    """As on a brand-new server: no admin yet."""
    monkeypatch.setattr(auth, "admin_exists", lambda db: False)


@pytest.fixture
def setup_off(monkeypatch):
    monkeypatch.setattr(settings, "first_run_setup", False)


def test_new_server_offers_setup_on_the_website_by_default(new_server):
    with SessionLocal() as db:
        assert auth.registration_open(db)
    assert "Set up the first admin account" in TestClient(app).get("/login").text


def test_public_server_never_offers_setup(new_server, setup_off):
    with SessionLocal() as db:
        assert not auth.registration_open(db)
    client = TestClient(app)
    assert "Set up the first admin account" not in client.get("/login").text
    name = f"intruder{next(_n)}"
    data = {"username": name, "email": f"{name}@example.com",
            "password": "long-password-1", "password_confirm": "long-password-1"}
    assert client.post("/register", data=data).status_code == 403
    with SessionLocal() as db:
        assert auth.find_user(db, name) is None


def test_script_makes_the_admin_who_can_log_in(setup_off, capsys):
    name = f"boss{next(_n)}"
    code = create_user.main(["--username", name, "--email", f"{name}@example.com",
                             "--role", "admin", "--password", "long-password-1", "--no-migrate"])
    assert code == 0 and "role admin" in capsys.readouterr().out
    with SessionLocal() as db:
        assert auth.find_user(db, name).role == Role.ADMIN
    r = TestClient(app).post("/login", data={"login": name, "password": "long-password-1"},
                             follow_redirects=False)
    assert r.status_code == 303


def test_script_reports_problems(capsys):
    code = create_user.main(["--username", "x", "--email", "not-an-email",
                             "--password", "x", "--no-migrate"])
    assert code == 1 and "email" in capsys.readouterr().err
