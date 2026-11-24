"""Roles (admin / arbiter / player), My account, and admin user management."""

import html

import pytest

from app.database import SessionLocal
from app.models import Role, Tournament, User
from app.security import verify_password
from app.services import auth
from tests.api.test_rounds import (
    PASSWORD,
    client_for,
    make_arbiter,
    make_tournament,
    make_user,
    pair,
)


def text(response) -> str:
    return html.unescape(response.text)


def user_named(username: str) -> User | None:
    with SessionLocal() as db:
        return auth.authenticate(db, username, PASSWORD) or db.query(User).filter_by(
            username=username
        ).one_or_none()


# ---------------------------------------------------------------- what each role may do

@pytest.mark.parametrize("role", [Role.ADMIN, Role.ARBITER])
def test_admins_and_arbiters_run_tournaments(role):
    client = client_for(make_user(role))
    assert client.get("/tournaments/new").status_code == 200
    assert "Create tournament" in client.get("/tournaments").text
    tid = make_tournament(make_arbiter(), "round_robin", 4)
    assert pair(client, tid, 1).status_code == 303
    page = client.get(f"/tournaments/{tid}").text
    assert "Remove tournament" in page and 'href="/tournaments/' + str(tid) + '/edit"' in page


def test_players_only_look():
    player = make_user()
    client = client_for(player)
    assert client.get("/tournaments/new").status_code == 403
    assert "Create tournament" not in client.get("/tournaments").text
    assert "Create a tournament" not in client.get("/").text  # dashboard card hidden

    # Even a tournament the player created earlier can't be run by them any more
    tid = make_tournament(player, "round_robin", 4)
    page = client.get(f"/tournaments/{tid}").text
    assert "Pair round 1" not in page and "Remove tournament" not in page
    assert f'href="/tournaments/{tid}/edit"' not in page
    assert pair(client, tid, 1).status_code == 403
    assert client.post(f"/tournaments/{tid}/delete").status_code == 403
    assert client.get(f"/tournaments/{tid}/edit").status_code == 403
    # ... but standings are visible
    pair(client_for(make_arbiter()), tid, 1)
    assert ">Standings <" in client.get(f"/tournaments/{tid}").text


def test_only_admins_manage_users_and_engines():
    arbiter = client_for(make_arbiter())
    player = client_for(make_user())
    for client in (arbiter, player):
        assert client.get("/admin/users").status_code == 403
        assert client.get("/admin/engines").status_code == 403
        assert client.post("/admin/users", data={"username": "x"}).status_code == 403
        assert 'href="/admin"' not in client.get("/").text
    admin = client_for(make_user(Role.ADMIN))
    assert admin.get("/admin/users").status_code == 200
    assert admin.get("/admin", follow_redirects=False).headers["location"] == "/admin/users"


def test_remove_a_tournament():
    arbiter = client_for(make_arbiter())
    tid = make_tournament(make_arbiter(), "round_robin", 4)
    pair(arbiter, tid, 1)
    r = arbiter.post(f"/tournaments/{tid}/delete", follow_redirects=True)
    assert "has been removed." in text(r)
    with SessionLocal() as db:
        assert db.get(Tournament, tid) is None


# ---------------------------------------------------------------- My account

def test_account_page_shows_details_and_no_picture_upload():
    name = make_user()
    page = text(client_for(name).get("/account"))
    assert f'value="{name}" disabled' in page  # username shown, not editable
    assert f'value="{name}@example.com"' in page and "player" in page
    assert 'type="file"' not in page  # no profile pictures
    assert client_for(None).get("/account", follow_redirects=False).status_code == 303


def test_edit_name_email_and_chess_accounts():
    name = make_user()
    client = client_for(name)
    r = client.post("/account/profile", data={
        "full_name": "Åsa Öberg", "email": "Asa@Example.com", "lichess_username": "asa_o",
        "fide_id": "1234567", "chesscom_username": "",
    })
    assert "Your details have been saved." in text(r)
    with SessionLocal() as db:
        u = db.query(User).filter_by(username=name).one()
        assert (u.full_name, u.email, u.lichess_username, u.fide_id) == (
            "Åsa Öberg", "asa@example.com", "asa_o", "1234567"
        )
    assert "Åsa Öberg" in text(client.get("/"))  # top bar shows the full name


def test_profile_validation():
    other, name = make_user(), make_user()
    client = client_for(name)
    r = client.post("/account/profile", data={"full_name": "", "email": f"{other}@example.com"})
    assert r.status_code == 422 and "Another account already uses this email." in text(r)
    r = client.post("/account/profile", data={"email": "nope", "fide_id": "12a"})
    assert "Enter a valid email address." in text(r) and "digits only" in text(r)


def test_change_password():
    name = make_user()
    client = client_for(name)

    def change(current, new, confirm):
        data = {"current_password": current, "new_password": new, "confirm_password": confirm}
        return client.post("/account/password", data=data)

    r = change("wrong", "brand-new-1", "brand-new-1")
    assert r.status_code == 422 and "That isn't your current password." in text(r)
    assert "Use at least 8 characters." in text(change(PASSWORD, "short", "short"))
    assert "don't match" in text(change(PASSWORD, "brand-new-1", "other-1234"))
    assert "Your password has been changed." in text(change(PASSWORD, "brand-new-1", "brand-new-1"))
    login = {"login": name, "password": "brand-new-1"}
    assert client_for(None).post("/login", data=login, follow_redirects=False).status_code == 303


# ---------------------------------------------------------------- Admin → Users

def test_admin_creates_accounts_with_a_role():
    admin = client_for(make_user(Role.ADMIN))

    def create(username, email, role):
        data = {"username": username, "email": email, "password": "start-pass-1", "role": role}
        return admin.post("/admin/users", data=data, follow_redirects=False)

    assert create("newarbiter", "na@example.com", "arbiter").status_code == 303
    assert "Account newarbiter (arbiter) has been created." in text(admin.get("/admin/users"))
    login = {"login": "newarbiter", "password": "start-pass-1"}
    assert client_for(None).post("/login", data=login, follow_redirects=False).status_code == 303
    r = create("newarbiter", "x@example.com", "player")
    assert r.status_code == 422 and "already taken" in text(r)


def test_admin_changes_roles_but_not_their_own():
    admin_name = make_user(Role.ADMIN)
    admin = client_for(admin_name)
    target = make_user()
    with SessionLocal() as db:
        tid = db.query(User).filter_by(username=target).one().id
        me = db.query(User).filter_by(username=admin_name).one().id
    admin.post(f"/admin/users/{tid}/role", data={"role": "arbiter"})
    with SessionLocal() as db:
        assert db.get(User, tid).role == "arbiter"
    r = admin.post(f"/admin/users/{me}/role", data={"role": "player"})
    assert r.status_code == 422 and "can't remove your own admin role" in text(r)


def test_admin_sets_a_new_password():
    admin = client_for(make_user(Role.ADMIN))
    target = make_user()
    with SessionLocal() as db:
        tid = db.query(User).filter_by(username=target).one().id
    admin.post(f"/admin/users/{tid}/password",
               data={"new_password": "reset-pass-1", "confirm_password": "reset-pass-1"})
    with SessionLocal() as db:
        assert verify_password(db.get(User, tid).password_hash, "reset-pass-1")


def test_admin_removes_accounts_but_keeps_what_they_created():
    admin_name = make_user(Role.ADMIN)
    admin = client_for(admin_name)
    arbiter = make_arbiter()
    tid = make_tournament(arbiter, "round_robin", 4)
    target_client = client_for(arbiter)
    with SessionLocal() as db:
        uid = db.query(User).filter_by(username=arbiter).one().id
        me = db.query(User).filter_by(username=admin_name).one().id
    r = admin.post(f"/admin/users/{uid}/delete", follow_redirects=True)
    assert f"The account {arbiter} has been removed." in text(r)
    with SessionLocal() as db:
        assert db.get(User, uid) is None
        assert db.get(Tournament, tid).created_by_id is None  # tournament stays
    assert "Log in" in target_client.get("/").text  # their session no longer works
    r = admin.post(f"/admin/users/{me}/delete")
    assert r.status_code == 422 and "can't remove your own account" in text(r)


def test_there_is_always_one_admin():
    from app.services import accounts

    with SessionLocal() as db:
        admins = db.query(User).filter_by(role="admin").all()
        for a in admins[1:]:
            a.role = "player"
        db.commit()
        only = admins[0] if admins else None
    if only is None:
        only_name = make_user(Role.ADMIN)
        with SessionLocal() as db:
            only = db.query(User).filter_by(username=only_name).one()
    with SessionLocal() as db:
        only = db.get(User, only.id)
        other = User(username="otheradmin", email="oa@example.com", password_hash="x",
                     role="player")
        db.add(other)
        db.commit()
        with pytest.raises(accounts.AccountError, match="at least one admin"):
            accounts.set_role(db, other, only, "player")
        with pytest.raises(accounts.AccountError, match="at least one admin"):
            accounts.delete_user(db, other, only)
