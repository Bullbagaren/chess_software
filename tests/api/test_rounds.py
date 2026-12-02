"""Pair button, missing-results warning (and overriding it), and results entry."""

import itertools
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.models import Game, Role, Round, Tournament
from app.services import auth, tournaments
from app.services.tournaments import PlayerEntry

_counter = itertools.count(1)
PASSWORD = "secret-pass-1"


def make_user(role: Role = Role.PLAYER) -> str:
    name = f"user{next(_counter)}"
    with SessionLocal() as db:
        auth.create_user(
            db, username=name, email=f"{name}@example.com", password=PASSWORD, role=role
        )
    return name


def make_arbiter() -> str:
    """Tournaments are created and run by arbiters (or admins)."""
    return make_user(Role.ARBITER)


def client_for(username: str | None) -> TestClient:
    client = TestClient(app)
    if username:
        login = {"login": username, "password": PASSWORD}
        r = client.post("/login", data=login, follow_redirects=False)
        assert r.status_code == 303
    return client


def make_tournament(organizer: str, fmt: str, n: int, **extra) -> int:
    with SessionLocal() as db:
        user = auth.authenticate(db, organizer, PASSWORD)
        players = [
            PlayerEntry(f"Player {i}", rating=str(2000 - i), team=f"Team {i % 5}") for i in range(n)
        ]
        t = tournaments.create_tournament(
            db, created_by=user, name=f"Test {fmt} {next(_counter)}", format=fmt,
            start_date=date.today().isoformat(), players=players, **extra,
        )
        return t.id


def pair(client: TestClient, tid: int, expected: int, ignore: bool = False):
    data = {"expected_round": str(expected)}
    if ignore:
        data["ignore_missing_results"] = "1"
    return client.post(f"/tournaments/{tid}/rounds", data=data, follow_redirects=False)


def games(tid: int, number: int) -> list[Game]:
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=number).one()
        return list(rnd.games)


def enter_all_results(client: TestClient, tid: int, number: int, result: str = "1-0"):
    data = {f"result_{g.id}": result for g in games(tid, number) if not g.is_bye}
    url = f"/tournaments/{tid}/rounds/{number}/results"
    r = client.post(url, data=data, follow_redirects=False)
    assert r.status_code == 303


# ---------------------------------------------------------------- pairing button

def test_organizer_sees_pair_button_and_pairs_round_one():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    assert "Pair round 1" in client.get(f"/tournaments/{tid}").text

    r = pair(client, tid, 1)
    assert r.status_code == 303
    page = client.get(r.headers["location"]).text
    assert "Round 1 has been paired." in page  # flash message
    assert "Pair round 2" in page
    assert len(games(tid, 1)) == 3


def test_other_users_and_visitors_cannot_pair():
    organizer, other = make_arbiter(), make_user()
    tid = make_tournament(organizer, "round_robin", 4)
    assert "Pair round 1" not in client_for(other).get(f"/tournaments/{tid}").text
    assert pair(client_for(other), tid, 1).status_code == 403
    visitor = client_for(None)
    assert "Pair round 1" not in visitor.get(f"/tournaments/{tid}").text
    assert pair(visitor, tid, 1).status_code == 303  # sent to the login page


def test_admins_and_arbiters_can_pair_any_tournament():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    assert pair(client_for(make_user(Role.ARBITER)), tid, 1).status_code == 303
    assert pair(client_for(make_user(Role.ADMIN)), tid, 2, ignore=True).status_code == 303


# ---------------------------------------------------------------- missing results

def test_missing_results_show_a_warning_instead_of_pairing():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    pair(client, tid, 1)
    first = games(tid, 1)[0]
    client.post(f"/tournaments/{tid}/rounds/1/results", data={f"result_{first.id}": "1-0"})

    r = pair(client, tid, 2)
    assert r.status_code == 409
    assert "2 games without a result" in r.text
    assert "Pair round 2 anyway" in r.text
    assert "Cancel — enter results" in r.text
    with SessionLocal() as db:
        assert db.query(Round).filter_by(tournament_id=tid).count() == 1  # nothing paired


def test_arbiter_can_ignore_the_warning():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    pair(client, tid, 1)

    r = pair(client, tid, 2, ignore=True)
    assert r.status_code == 303
    page = client.get(r.headers["location"]).text
    assert "Round 2 has been paired. Games without a result counted as 0 points" in page
    with SessionLocal() as db:
        rnd2 = db.query(Round).filter_by(tournament_id=tid, number=2).one()
        assert rnd2.paired_with_missing_results
    assert "Paired while earlier results were missing." in page


def test_no_warning_once_all_results_are_in():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1, "½-½")
    assert pair(client, tid, 2).status_code == 303


def test_page_shows_how_many_results_are_missing():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    pair(client, tid, 1)
    page = client.get(f"/tournaments/{tid}").text
    assert "3 results missing" in page


# ---------------------------------------------------------------- results entry

def test_results_are_saved_and_can_be_cleared():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    g1, g2 = games(tid, 1)
    r = client.post(
        f"/tournaments/{tid}/rounds/1/results",
        data={f"result_{g1.id}": "0-1", f"result_{g2.id}": "½-½"},
    )
    assert "Saved 2 results for round 1." in r.text
    assert [g.result for g in games(tid, 1)] == ["0-1", "½-½"]

    r = client.post(f"/tournaments/{tid}/rounds/1/results", data={f"result_{g2.id}": ""})
    assert "1 result still missing" in r.text
    assert games(tid, 1)[1].result is None


def test_invalid_result_is_rejected_and_nothing_is_saved():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    g1, g2 = games(tid, 1)
    data = {f"result_{g1.id}": "1-0", f"result_{g2.id}": "2-0"}
    r = client.post(f"/tournaments/{tid}/rounds/1/results", data=data)
    assert "Invalid result" in r.text and "Nothing was saved." in r.text
    assert [g.result for g in games(tid, 1)] == [None, None]


def test_draw_accepts_ascii_and_half_sign():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    g1, g2 = games(tid, 1)
    data = {f"result_{g1.id}": "1/2-1/2", f"result_{g2.id}": "½-½"}
    client.post(f"/tournaments/{tid}/rounds/1/results", data=data)
    assert [g.result for g in games(tid, 1)] == ["½-½", "½-½"]
    page = client.get(f"/tournaments/{tid}").text
    assert page.count('value="1/2-1/2" selected') == 2  # dropdowns show the saved draws


def test_visitors_see_results_but_no_inputs():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    pair(client_for(organizer), tid, 1)
    page = client_for(None).get(f"/tournaments/{tid}").text
    assert "result-select" not in page and "Save results" not in page


# ---------------------------------------------------------------- edge cases

def test_double_submit_does_not_pair_twice():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    r = pair(client, tid, 1)  # the same button pressed again
    assert "Round 1 has already been paired." in client.get(r.headers["location"]).text
    with SessionLocal() as db:
        assert db.query(Round).filter_by(tournament_id=tid).count() == 1


def test_button_disappears_after_the_last_round():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)  # 3 rounds
    client = client_for(organizer)
    for n in (1, 2, 3):
        pair(client, tid, n)
        enter_all_results(client, tid, n)
    page = client.get(f"/tournaments/{tid}").text
    assert "Pair round 4" not in page and "All 3 rounds paired." in page


def test_upcoming_tournament_starts_when_round_one_is_paired():
    organizer = make_arbiter()
    with SessionLocal() as db:
        user = auth.authenticate(db, organizer, PASSWORD)
        t = tournaments.create_tournament(
            db, created_by=user, name="Future cup", format="round_robin",
            start_date="2099-01-01", players=[PlayerEntry("A"), PlayerEntry("B")],
        )
        tid = t.id
        assert t.status == "upcoming"
    pair(client_for(organizer), tid, 1)
    with SessionLocal() as db:
        assert db.get(Tournament, tid).status == "ongoing"


def test_knockout_has_no_pairing_yet():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "knockout", 4)
    page = client_for(organizer).get(f"/tournaments/{tid}").text
    assert "Pair round 1" not in page and "isn't available yet" in page


def test_schackfyran_draws_tables_and_pairs_within_them():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 40, rounds="5", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    round_one = games(tid, 1)
    assert all(g.table for g in round_one)
    assert max(g.board for g in round_one) <= 5  # never more boards than the table has
    with SessionLocal() as db:
        players = db.get(Tournament, tid).players
        assert all(p.table and p.start_number for p in players)
    page = client.get(f"/tournaments/{tid}").text
    assert re.search(r"[A-Z] · \d", page)  # seats shown as "Table · Board"
    pair(client, tid, 2, ignore=True)  # missing results counted as 0 for Monrad too
    assert len(games(tid, 2)) == 20


@pytest.mark.skipif(
    not Path(settings.bbppairings_path).is_file(), reason="Swiss engine only in the Docker image"
)
def test_swiss_with_missing_results_paired_anyway():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "swiss", 12, rounds="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    with SessionLocal() as db:
        assert db.get(Tournament, tid).initial_colour in ("W", "B")  # drawn by lot
    g = games(tid, 1)[0]
    client.post(f"/tournaments/{tid}/rounds/1/results", data={f"result_{g.id}": "1-0"})
    assert pair(client, tid, 2).status_code == 409
    r = pair(client, tid, 2, ignore=True)
    assert "Round 2 has been paired." in client.get(r.headers["location"]).text


# ---------------------------------------------------------------- feedback after saving

def _feedback(page: str) -> str:
    import html as _html
    import re as _re
    match = _re.search(r'<div class="results-feedback.*?<span>(.*?)</span>\s*</div>', page, _re.S)
    return _html.unescape(match.group(1)) if match else ""


def test_saving_shows_feedback_in_the_round_and_marks_saved_rows():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 6)
    client = client_for(organizer)
    pair(client, tid, 1)
    g1, g2, _ = games(tid, 1)
    url = f"/tournaments/{tid}/rounds/1/results"

    r = client.post(url, data={f"result_{g1.id}": "1-0", f"result_{g2.id}": "0-1"})
    assert r.url.fragment == "rounds"  # lands on the round, where the message is
    assert _feedback(r.text) == "Saved 2 results for round 1. 1 result still missing."
    assert 'class="flash flash-success" id="results-feedback"' in r.text
    assert r.text.count("just-updated") == 2  # the saved rows light up

    # Shown once: a reload doesn't repeat it
    assert _feedback(client.get(f"/tournaments/{tid}?round=1").text) == ""

    r = client.post(url, data={f"result_{g1.id}": "1-0"})
    assert _feedback(r.text) == "Nothing to save — no results were changed. 1 result still missing."
    assert "flash-info" in r.text

    g3 = games(tid, 1)[2]
    r = client.post(url, data={f"result_{g3.id}": "1/2-1/2"})
    assert _feedback(r.text) == "Saved 1 result for round 1. All results of round 1 are in."

    r = client.post(url, data={f"result_{g3.id}": "5-0"})
    assert "Nothing was saved" in _feedback(r.text) and "flash-error" in r.text


def test_feedback_only_on_the_round_that_was_saved():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    pair(client, tid, 2)
    g = games(tid, 2)[0]
    client.post(f"/tournaments/{tid}/rounds/2/results", data={f"result_{g.id}": "1-0"},
                follow_redirects=False)
    assert _feedback(client.get(f"/tournaments/{tid}?round=1").text) == ""


def test_save_button_and_unsaved_counter_are_there():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    page = client.get(f"/tournaments/{tid}").text
    assert 'id="save-results"' in page and 'id="unsaved-note" hidden' in page


# ---------------------------------------------------------------- finishing automatically

def _status(tid: int) -> str:
    from app.models import Tournament
    with SessionLocal() as db:
        return db.get(Tournament, tid).status


def test_tournament_finishes_when_the_last_round_is_complete_and_reopens_on_correction():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)  # 3 rounds
    client = client_for(organizer)
    for number in (1, 2):
        pair(client, tid, number)
        enter_all_results(client, tid, number)
        assert _status(tid) == "ongoing"  # earlier rounds don't finish it
    pair(client, tid, 3)
    g1, g2 = games(tid, 3)
    url = f"/tournaments/{tid}/rounds/3/results"

    r = client.post(url, data={f"result_{g1.id}": "1-0"})
    assert _status(tid) == "ongoing" and "now finished" not in _feedback(r.text)
    r = client.post(url, data={f"result_{g2.id}": "0-1"})
    assert _status(tid) == "finished"
    assert _feedback(r.text).endswith(" The tournament is now finished.")
    assert "Pair round" not in r.text

    # The arbiter can still correct; removing a last-round result reopens it
    r = client.post(url, data={f"result_{g2.id}": ""})
    assert _status(tid) == "ongoing" and "ongoing again" in _feedback(r.text)
    client.post(url, data={f"result_{g2.id}": "1/2-1/2"})
    assert _status(tid) == "finished"
