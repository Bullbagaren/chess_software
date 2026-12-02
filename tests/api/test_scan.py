"""Scanning results from the printed QR codes."""

import html

import pytest

from app.database import SessionLocal
from app.models import Game, Role, Round
from tests.api.test_rounds import client_for, make_arbiter, make_tournament, make_user, pair


def text(response) -> str:
    return html.unescape(response.text)


def setup(fmt: str = "schackfyran", players: int = 6) -> tuple[int, list[int]]:
    """A paired tournament; returns its id and the ids of the played games of round 1."""
    organizer = make_arbiter()
    extra = {"rounds": "3", "boards_per_table": "3"} if fmt == "schackfyran" else {}
    tid = make_tournament(organizer, fmt, players, **extra)
    assert pair(client_for(organizer), tid, 1).status_code == 303
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        return tid, [g.id for g in rnd.games if not g.is_bye]


def result_of(game_id: int) -> str | None:
    with SessionLocal() as db:
        return db.get(Game, game_id).result


def scanner() -> object:
    return client_for(make_user(Role.FUNCTIONARY))


def scan(client, code: str, replace: bool = False):
    return client.post("/scan", json={"code": code, "replace": replace})


# ---------------------------------------------------------------- who may scan

def test_scan_page_for_functionaries_arbiters_and_admins_only():
    for role in (Role.FUNCTIONARY, Role.ARBITER, Role.ADMIN):
        page = client_for(make_user(role)).get("/scan")
        assert page.status_code == 200 and "Scan results" in page.text
        assert 'href="/scan"' in page.text
    player = client_for(make_user())
    assert player.get("/scan").status_code == 403
    assert 'href="/scan"' not in player.get("/").text
    _, (gid, *_) = setup()
    r = scan(player, f"3-1 G{gid}")
    assert r.status_code == 403 and result_of(gid) is None
    assert client_for(None).post("/scan", json={"code": f"3-1 G{gid}"}).status_code == 401


def test_functionary_cannot_run_tournaments():
    tid, _ = setup()
    functionary = scanner()
    assert pair(functionary, tid, 2, ignore=True).status_code == 403
    assert functionary.get(f"/tournaments/{tid}/rounds/1/print").status_code == 403
    assert functionary.get("/admin/users").status_code == 403


def test_admin_can_create_functionary_accounts():
    admin = client_for(make_user(Role.ADMIN))
    page = text(admin.get("/admin/users"))
    assert '<option value="functionary"' in page and "Scans results from the printed" in page
    data = {"username": "scanner1", "email": "scanner1@example.com",
            "password": "given-pass-1", "role": "functionary"}
    assert admin.post("/admin/users", data=data, follow_redirects=False).status_code == 303


# ---------------------------------------------------------------- scanning

@pytest.mark.parametrize(("label", "stored"), [("3-1", "1-0"), ("2-2", "½-½"), ("1-3", "0-1")])
def test_each_code_saves_its_result(label, stored):
    _, (gid, *_) = setup()
    r = scan(scanner(), f"{label} G{gid}")
    data = r.json()
    assert r.status_code == 200 and data["status"] == "saved"
    assert data["result_label"] == label and data["previous"] is None
    assert data["game"]["seat"].startswith("Table A · Board")
    assert result_of(gid) == stored


def test_scanning_again_is_harmless_and_conflicts_need_confirmation():
    _, (gid, *_) = setup()
    client = scanner()
    scan(client, f"3-1 G{gid}")
    assert scan(client, f"3-1 G{gid}").json()["status"] == "unchanged"

    r = scan(client, f"1-3 G{gid}").json()
    assert r["status"] == "conflict" and r["previous_label"] == "3-1" and r["result_label"] == "1-3"
    assert result_of(gid) == "1-0"  # not overwritten without asking

    r = scan(client, f"1-3 G{gid}", replace=True).json()
    assert r["status"] == "saved" and r["previous_label"] == "3-1"
    assert result_of(gid) == "0-1"


def test_undo_puts_back_what_was_there():
    _, (gid, *_) = setup()
    client = scanner()
    first = scan(client, f"2-2 G{gid}").json()
    body = {"game_id": gid, "result": first["result"], "previous": None}
    r = client.post("/scan/undo", json=body)
    assert r.status_code == 200 and result_of(gid) is None

    scan(client, f"3-1 G{gid}")
    second = scan(client, f"1-3 G{gid}", replace=True).json()
    body = {"game_id": gid, "result": second["result"], "previous": second["previous"]}
    assert client.post("/scan/undo", json=body).status_code == 200
    assert result_of(gid) == "1-0"
    # Changed by someone else since: undo refuses
    scan(client, f"2-2 G{gid}", replace=True)
    r = client.post("/scan/undo", json=body)
    assert r.status_code == 409 and result_of(gid) == "½-½"


@pytest.mark.parametrize(
    ("code", "message"),
    [("hello world", "isn't a result code"), ("3-1 G999999", "doesn't exist"),
     ("5-0 G{gid}", "is not a result")],
)
def test_bad_codes_are_refused(code, message):
    _, (gid, *_) = setup()
    r = scan(scanner(), code.format(gid=gid))
    assert r.status_code == 422 and message in r.json()["error"]
    assert result_of(gid) is None


def test_byes_have_no_result_to_scan():
    tid, _ = setup(players=7)
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=1).one()
        (bye_id,) = [g.id for g in rnd.games if g.is_bye]
    r = scan(scanner(), f"3-1 G{bye_id}")
    assert r.status_code == 422 and "bye" in r.json()["error"]


def test_scanned_results_show_on_the_tournament_page():
    tid, (gid, *_) = setup()
    scan(scanner(), f"3-1 G{gid}")
    page = text(client_for(make_user()).get(f"/tournaments/{tid}?round=1"))
    assert "3-1" in page


def test_other_formats_scan_their_own_labels():
    _, (gid, *_) = setup("round_robin", 4)
    client = scanner()
    assert scan(client, f"1/2-1/2 G{gid}").json()["status"] == "saved"
    assert result_of(gid) == "½-½"
    assert scan(client, f"3-1 G{gid}").status_code == 422  # not a round-robin result


# ---------------------------------------------------------------- tournament page stays current

def test_tournament_page_is_never_cached_and_dropdowns_are_not_restored():
    tid, _ = setup()
    r = client_for(make_arbiter()).get(f"/tournaments/{tid}?round=1")
    assert r.headers["cache-control"] == "no-store"
    assert 'id="round-results"' in r.text and 'autocomplete="off"' in r.text


def test_live_endpoint_shows_scanned_results():
    tid, (gid, *_) = setup()
    viewer = client_for(make_user())  # players see results too
    before = viewer.get(f"/tournaments/{tid}/rounds/1/live").json()
    assert before["games"][str(gid)] == {"result": None, "label": None}
    missing = before["missing"]

    scan(scanner(), f"3-1 G{gid}")
    r = viewer.get(f"/tournaments/{tid}/rounds/1/live")
    assert r.headers["cache-control"] == "no-store"
    after = r.json()
    assert after["games"][str(gid)] == {"result": "1-0", "label": "3-1"}
    assert after["missing"] == missing - 1
    assert after["tournament_missing"] == before["tournament_missing"] - 1
    assert viewer.get(f"/tournaments/{tid}/rounds/9/live").status_code == 404
    assert client_for(None).get(f"/tournaments/{tid}/rounds/1/live",
                                headers={"Accept": "application/json"}).status_code == 401


def test_scanning_the_last_result_finishes_the_tournament_and_undo_reopens_it():
    from app.models import Tournament
    from tests.api.test_rounds import enter_all_results

    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)  # 3 rounds
    arbiter = client_for(organizer)
    for number in (1, 2):
        pair(arbiter, tid, number)
        enter_all_results(arbiter, tid, number)
    pair(arbiter, tid, 3)
    with SessionLocal() as db:
        rnd = db.query(Round).filter_by(tournament_id=tid, number=3).one()
        last_ids = [g.id for g in rnd.games]

    def status():
        with SessionLocal() as db:
            return db.get(Tournament, tid).status

    client = scanner()
    assert scan(client, f"1-0 G{last_ids[0]}").json()["tournament_change"] is None
    last = scan(client, f"0-1 G{last_ids[1]}").json()
    assert last["status"] == "saved" and last["tournament_change"] == "finished"
    assert status() == "finished"

    # Finished: no more scans, but Undo of that very scan still works and reopens it
    assert "ask an arbiter" in scan(client, f"1-0 G{last_ids[1]}", replace=True).json()["error"]
    body = {"game_id": last_ids[1], "result": last["result"], "previous": None}
    r = client.post("/scan/undo", json=body).json()
    assert r == {"status": "undone", "tournament_change": "reopened"} and status() == "ongoing"
