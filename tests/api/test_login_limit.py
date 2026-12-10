"""Too many failed logins lock the login for a while (HTTP 429), without checking the password."""

from fastapi.testclient import TestClient

from app.main import app
from app.models import Role
from app.services.login_limit import LIMITS
from tests.api.test_rounds import PASSWORD, make_user


def post(client, login, password):
    data = {"login": login, "password": password}
    return client.post("/login", data=data, follow_redirects=False)


def test_locked_after_too_many_wrong_passwords_even_with_the_right_one():
    user = make_user(Role.PLAYER)
    client = TestClient(app)
    for _ in range(LIMITS["pair"]):
        assert post(client, user, "wrong-password").status_code == 401
    r = post(client, user, PASSWORD)
    assert r.status_code == 429
    assert "Too many failed logins. Try again in 15 minutes." in r.text
    assert int(r.headers["retry-after"]) > 0
    assert "chess_session" not in r.cookies


def test_username_email_and_capitals_count_as_one_account():
    user = make_user(Role.PLAYER)
    client = TestClient(app)
    typed = [user, user.upper(), f"{user}@example.com", user, f"{user}@example.com"]
    for login in typed[: LIMITS["pair"]]:
        assert post(client, login, "wrong-password").status_code == 401
    assert post(client, user, PASSWORD).status_code == 429


def test_a_mistake_or_two_then_the_right_password_works():
    user = make_user(Role.PLAYER)
    client = TestClient(app)
    for _ in range(LIMITS["pair"] - 1):
        post(client, user, "wrong-password")
    assert post(client, user, PASSWORD).status_code == 303
    # Forgotten after logging in
    client = TestClient(app)
    for _ in range(LIMITS["pair"] - 1):
        assert post(client, user, "wrong-password").status_code == 401


def test_another_player_at_the_same_address_is_not_locked_out():
    anna, bertil = make_user(Role.PLAYER), make_user(Role.PLAYER)
    client = TestClient(app)
    for _ in range(LIMITS["pair"]):
        post(client, anna, "wrong-password")
    assert post(client, bertil, PASSWORD).status_code == 303
