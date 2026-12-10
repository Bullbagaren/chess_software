"""FIDE report (TRF26) of a finished tournament."""

import html

import pytest

from app.database import SessionLocal
from app.integrations import ssf
from app.models import Tournament, TournamentPlayer
from app.services import fide_report
from tests.api.test_rounds import client_for, enter_all_results, make_arbiter, make_tournament, make_user, pair


def text(response) -> str:
    return html.unescape(response.text)


def finished(fmt: str = "round_robin", players: int = 4) -> tuple[int, object]:
    """A finished tournament (every round paired and every result 1-0)."""
    organizer = make_arbiter()
    tid = make_tournament(organizer, fmt, players)
    client = client_for(organizer)
    number = 1
    while pair(client, tid, number).status_code == 303:
        enter_all_results(client, tid, number)
        with SessionLocal() as db:
            if db.get(Tournament, tid).status == "finished":
                break
        number += 1
    with SessionLocal() as db:
        assert db.get(Tournament, tid).status == "finished"
    return tid, client


def player_lines(trf: str) -> list[str]:
    return [line for line in trf.split("\r\n") if line.startswith("001")]


# ---------------------------------------------------------------- helpers

@pytest.mark.parametrize(("name", "expected"), [
    ("Nils Grandelius", "Grandelius, Nils"),
    ("Anna Maria Öberg", "Oberg, Anna Maria"),
    ("Carlsen, Magnus", "Carlsen, Magnus"),
    ("Åsa", "Asa"),
])
def test_names_are_written_last_name_first_in_ascii(name, expected):
    assert fide_report.trf_name(name) == expected


@pytest.mark.parametrize(("typed", "code", "kind"), [
    ("90+30", "5400+30", "standard"),
    ("90' + 30''", "5400+30", "standard"),
    ("15 min + 10 s", "900+10", "rapid"),
    ("3+2", "180+2", "blitz"),
    ("60", "3600", "standard"),
    ("40 moves in 2 hours", None, "standard"),
])
def test_time_control_codes(typed, code, kind):
    assert fide_report.encoded_time_control(typed) == code
    assert fide_report.rating_kind(typed) == kind


# ---------------------------------------------------------------- the file

def test_trf_header_and_player_lines_follow_the_columns():
    tid, client = finished("round_robin", players=4)
    with SessionLocal() as db:
        t = db.get(Tournament, tid)
        t.city, t.federation, t.chief_arbiter, t.time_control = "Lund", "SWE", "Anna Arbiter 1712345", "90+30"
        top = min(t.players, key=lambda p: p.seed)
        top.fide_id, top.federation, top.sex, top.title, top.fide_rating = "1710400", "SWE", "m", "GM", 2601
        db.commit()
    r = client.get(f"/tournaments/{tid}/fide-report.trf")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"] and ".trf" in r.headers["content-disposition"]
    trf = r.content.decode("ascii")
    lines = trf.split("\r\n")
    assert trf.endswith("\r\n")
    assert lines[0].startswith("012 ")
    for tag, value in (("022", "Lund"), ("032", "SWE"), ("062", "4"), ("072", "1"),
                       ("102", "Anna Arbiter 1712345"), ("122", "90+30"), ("142", "3"),
                       ("192", "FIDE_ROUNDROBIN"), ("222", "5400+30")):
        assert f"{tag} {value}" in lines, tag
    rounds_line = next(line for line in lines if line.startswith("132"))
    assert rounds_line[91:99].count("/") == 2  # round 1 date at columns 92-99 (YY/MM/DD)

    players = player_lines(trf)
    assert len(players) == 4
    first = players[0]
    assert first[4:8] == "   1"  # starting rank
    assert first[9] == "m" and first[10:13] == " GM"
    assert first[48:52] == "2601" and first[53:56] == "SWE" and first[57:68] == "    1710400"
    # 3 rounds, each: opponent (4), colour, result — 10 columns apart
    for i in range(3):
        entry = first[91 + 10 * i: 100 + 10 * i]
        assert entry[4] == " " and entry[5] in "wb" and entry[6] == " " and entry[7] in "10="
    # Points (81-84) match the games: a win is "1", every result was 1-0
    for line in players:
        wins = sum(1 for i in range(3) if line[99 + 10 * i - 1] == "1")
        assert float(line[80:84]) == wins
        assert line[85:89].strip().isdigit()  # rank


def test_bye_is_a_pairing_allocated_bye():
    tid, client = finished("round_robin", players=3)
    trf = client.get(f"/tournaments/{tid}/fide-report.trf").content.decode("ascii")
    assert any("0000 - U" in line for line in player_lines(trf))


def test_schackfyran_scoring_is_declared():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 4, rounds="1", boards_per_table="2")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    trf = client.get(f"/tournaments/{tid}/fide-report.trf").content.decode("ascii")
    line = next(line for line in trf.split("\r\n") if line.startswith("162"))
    assert line[5] == "W" and line[6:10] == " 3.0" and line[14] == "D" and line[23] == "L"


# ---------------------------------------------------------------- page and access

def test_button_only_on_finished_tournaments_for_arbiters():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    assert "FIDE report" not in client.get(f"/tournaments/{tid}").text
    assert client.get(f"/tournaments/{tid}/fide-report").status_code == 409

    tid, client = finished()
    assert f'href="/tournaments/{tid}/fide-report"' in client.get(f"/tournaments/{tid}").text
    assert "Download TRF" in client.get(f"/tournaments/{tid}/fide-report").text
    player = client_for(make_user())
    assert "fide-report" not in player.get(f"/tournaments/{tid}").text
    assert player.get(f"/tournaments/{tid}/fide-report.trf").status_code == 403


def test_saving_details_and_errors():
    tid, client = finished()
    with SessionLocal() as db:
        p = min(db.get(Tournament, tid).players, key=lambda x: x.seed)
        pid = p.id
    data = {"city": "Malmö", "federation": "swe", "chief_arbiter": "A. Arbiter",
            "deputy_arbiters": "B. Deputy\nC. Deputy",
            f"fide_id_{pid}": "1710400", f"federation_{pid}": "swe", f"sex_{pid}": "w",
            f"title_{pid}": "WFM", f"fide_rating_{pid}": "2100"}
    r = client.post(f"/tournaments/{tid}/fide-report", data=data, follow_redirects=True)
    assert "The FIDE details are saved." in text(r)
    with SessionLocal() as db:
        t = db.get(Tournament, tid)
        p = db.get(TournamentPlayer, pid)
        assert (t.city, t.federation, p.fide_id, p.federation, p.sex, p.title, p.fide_rating) == (
            "Malmö", "SWE", "1710400", "SWE", "w", "WFM", 2100)
    trf = client.get(f"/tournaments/{tid}/fide-report.trf").content.decode("ascii")
    assert "022 Malmo" in trf and "112 B. Deputy\r\n112 C. Deputy" in trf

    bad = {**data, f"fide_id_{pid}": "17-10", f"fide_rating_{pid}": "abc", "federation": "Sweden"}
    r = client.post(f"/tournaments/{tid}/fide-report", data=bad)
    assert r.status_code == 422
    page = text(r)
    assert "Digits only." in page and "A rating, e.g. 1850." in page and "Three letters, e.g. SWE." in page
    with SessionLocal() as db:
        assert db.get(TournamentPlayer, pid).fide_id == "1710400"  # nothing saved


def test_checks_list_what_is_missing():
    tid, client = finished()
    page = text(client.get(f"/tournaments/{tid}/fide-report"))
    assert "Fill in the chief arbiter" in page
    assert "4 players have no FIDE ID" in page


# ---------------------------------------------------------------- filling in from SSF (faked)

def test_fill_in_from_ssf_by_name_and_keeps_typed_values(monkeypatch):
    tid, client = finished()
    with SessionLocal() as db:
        players = sorted(db.get(Tournament, tid).players, key=lambda p: p.seed)
        names = [(p.id, p.name) for p in players]
    (p1, n1), (p2, n2), (p3, n3), _ = names
    first1, last1 = n1.rsplit(" ", 1)
    first3, last3 = n3.rsplit(" ", 1)

    async def fake_search(http, first, last):
        if (first, last) == (first1, last1):
            return [{"firstName": first1, "lastName": last1, "fideid": 1710400, "sex": 0}]
        if (first, last) == (first3, last3):  # two members with the same name
            return [{"firstName": first3, "lastName": last3, "fideid": 1, "sex": 0},
                    {"firstName": first3, "lastName": last3, "fideid": 2, "sex": 1}]
        return []

    async def fake_player(http, player_id, day):
        if player_id == "1710400":
            return {"fideid": 1710400, "sex": 0,
                    "elo": {"rating": 2601, "title": "GM", "rapidRating": 2611, "blitzRating": 2592}}
        return None

    monkeypatch.setattr(ssf, "search", fake_search)
    monkeypatch.setattr(ssf, "player", fake_player)
    form = {f"fide_id_{pid}": "" for pid, _ in names}
    form[f"fide_rating_{p1}"] = "2500"  # typed by hand: kept
    r = client.post(f"/tournaments/{tid}/fide-report/fill", data=form, follow_redirects=True)
    page = text(r)
    assert "Filled in from SSF / linked accounts: 1 player." in page
    assert f"Several SSF members share the name of: <strong>{n3}</strong>" in page
    with SessionLocal() as db:
        p = db.get(TournamentPlayer, p1)
        assert (p.fide_id, p.sex, p.title, p.fide_rating) == ("1710400", "m", "GM", 2500)
        assert db.get(TournamentPlayer, p3).fide_id is None
        assert db.get(Tournament, tid).federation == "SWE"


from tests.api.test_swap_colours import needs_swiss_engine  # noqa: E402


@needs_swiss_engine
def test_swiss_initial_colour_is_the_drawn_one():
    tid, client = finished("swiss", players=9)
    with SessionLocal() as db:
        drawn = db.get(Tournament, tid).initial_colour  # "W" / "B"
    trf = client.get(f"/tournaments/{tid}/fide-report.trf").content.decode("ascii")
    assert f"152 {drawn}" in trf.split("\r\n")
    assert "192 FIDE_DUTCH" in trf
