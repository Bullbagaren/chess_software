"""Nothing but the login screen without logging in; first login asks for a new password."""

import html

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Role, User
from app.services import auth
from tests.api.test_rounds import PASSWORD, client_for, make_tournament, make_user


def text(response) -> str:
    return html.unescape(response.text)


def anonymous() -> TestClient:
    return TestClient(app)


# ---------------------------------------------------------------- not logged in

@pytest.mark.parametrize(
    "path", ["/", "/tournaments", "/tournaments/new", "/analysis", "/analysis?example=1",
             "/stats", "/account", "/admin", "/admin/users", "/admin/engines"],
)
def test_every_page_sends_visitors_to_the_login_screen(path):
    r = anonymous().get(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_redirect_remembers_where_you_were_going():
    tid = make_tournament(make_user(Role.ARBITER), "round_robin", 4)
    r = anonymous().get(f"/tournaments/{tid}", follow_redirects=False)
    assert r.headers["location"] == f"/login?next=/tournaments/{tid}"
    name = make_user()
    client = anonymous()
    login = {"login": name, "password": PASSWORD, "next": f"/tournaments/{tid}"}
    r = client.post("/login", data=login, follow_redirects=False)
    assert r.headers["location"] == f"/tournaments/{tid}"


def test_background_requests_get_401_not_a_page():
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    r = anonymous().post("/analysis/move", json={"fen": start, "uci": "e2e4"})
    assert r.status_code == 401 and r.json() == {"error": "Log in first."}
    r = anonymous().post("/tournaments/1/rounds", data={}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_screen_health_and_styles_stay_reachable():
    client = anonymous()
    assert client.get("/login").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/static/css/main.css").status_code == 200


def test_login_screen_has_no_sign_up_and_no_menu():
    make_user(Role.ADMIN)  # a server with an admin
    page = text(anonymous().get("/login"))
    assert "Create account" not in page and 'href="/register"' not in page
    assert "Accounts are created by an administrator" in page
    for link in ('href="/analysis"', 'href="/tournaments"', 'href="/admin"', "Log out"):
        assert link not in page  # nothing to see before logging in


def test_public_sign_up_is_closed_once_there_is_an_admin():
    make_user(Role.ADMIN)
    assert "No public sign-up" in text(anonymous().get("/register"))
    data = {"username": "sneaky", "email": "s@example.com", "password": "secret-123",
            "password_confirm": "secret-123"}
    assert anonymous().post("/register", data=data).status_code == 403
    with SessionLocal() as db:
        assert not auth.registration_open(db)
        assert db.query(User).filter_by(username="sneaky").first() is None


# ---------------------------------------------------------------- first login

def admin_creates(username: str) -> None:
    admin = client_for(make_user(Role.ADMIN))
    data = {"username": username, "email": f"{username}@example.com",
            "password": "given-pass-1", "role": "player"}
    assert admin.post("/admin/users", data=data, follow_redirects=False).status_code == 303


def login(username: str, password: str) -> tuple[TestClient, object]:
    client = anonymous()
    r = client.post("/login", data={"login": username, "password": password},
                    follow_redirects=False)
    return client, r


def test_first_login_must_choose_a_new_password():
    admin_creates("firsttimer")
    client, r = login("firsttimer", "given-pass-1")
    assert r.headers["location"] == "/account/new-password"
    page = text(client.get("/account/new-password"))
    assert "Choose your password" in page and "set by an administrator" in page
    assert 'href="/analysis"' not in page  # no menu until it's done

    # Every other page leads back here until the password is changed
    for path in ("/", "/tournaments", "/analysis", "/account"):
        r = client.get(path, follow_redirects=False)
        assert r.headers["location"] == "/account/new-password", path

    def choose(new, confirm):
        return client.post("/account/new-password",
                           data={"new_password": new, "confirm_password": confirm})

    assert "Choose a different password" in text(choose("given-pass-1", "given-pass-1"))
    assert "don't match" in text(choose("mine-pass-1", "other-pass-1"))
    assert "at least 8" in text(choose("short", "short"))
    r = choose("mine-pass-1", "mine-pass-1")
    assert "Your new password is saved. Welcome!" in text(r)
    assert client.get("/tournaments", follow_redirects=False).status_code == 200

    # From now on: normal login with the own password, the old one no longer works
    _, r = login("firsttimer", "mine-pass-1")
    assert r.headers["location"] == "/"
    _, r = login("firsttimer", "given-pass-1")
    assert r.status_code == 401


def test_admin_password_reset_asks_for_a_new_password_again():
    name = make_user()
    admin = client_for(make_user(Role.ADMIN))
    with SessionLocal() as db:
        uid = db.query(User).filter_by(username=name).one().id
    admin.post(f"/admin/users/{uid}/password",
               data={"new_password": "reset-pass-1", "confirm_password": "reset-pass-1"})
    assert "password not chosen yet" in text(admin.get("/admin/users"))
    _, r = login(name, "reset-pass-1")
    assert r.headers["location"] == "/account/new-password"


def test_own_accounts_are_not_forced():
    name = make_user()  # created directly, e.g. with scripts/create_user.py
    _, r = login(name, PASSWORD)
    assert r.headers["location"] == "/"
