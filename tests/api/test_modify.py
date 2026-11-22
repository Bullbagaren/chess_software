"""Modify page: withdraw / reinstate, edit players, late entries."""

import html
from pathlib import Path

import pytest

from app.config import settings
from app.database import SessionLocal
from app.models import Tournament, TournamentPlayer
from app.services.tournaments import get_tournament
from tests.api.test_rounds import (
    client_for,
    enter_all_results,
    games,
    make_tournament,
    make_user,
    pair,
)


def text(response) -> str:
    """Page text with HTML entities decoded (so "won't" matches "won&#39;t")."""
    return html.unescape(response.text)


def players_of(tid) -> dict[str, TournamentPlayer]:
    with SessionLocal() as db:
        return {p.name: p for p in get_tournament(db, tid).players}


def paired_names(tid, number) -> set[str]:
    names = set()
    for g in games(tid, number):
        with SessionLocal() as db:
            names.add(db.get(TournamentPlayer, g.white_id).name)
            if g.black_id:
                names.add(db.get(TournamentPlayer, g.black_id).name)
    return names


def edit_form(tid) -> dict[str, str]:
    """The current values of the players form, as the page would submit them."""
    data = {}
    for p in players_of(tid).values():
        data[f"name_{p.id}"] = p.name
        data[f"team_{p.id}"] = p.team or ""
        data[f"rating_{p.id}"] = str(p.rating or "")
    return data


# ---------------------------------------------------------------- access

def test_only_arbiters_see_and_open_the_modify_page():
    organizer, other = make_user(), make_user()
    tid = make_tournament(organizer, "round_robin", 4)
    org, oth = client_for(organizer), client_for(other)
    assert f'href="/tournaments/{tid}/edit"' in text(org.get(f"/tournaments/{tid}"))
    detail = text(oth.get(f"/tournaments/{tid}"))
    assert f'href="/tournaments/{tid}/edit"' not in detail
    assert f'href="/tournaments/{tid}/edit"' not in text(oth.get("/tournaments"))
    assert oth.get(f"/tournaments/{tid}/edit").status_code == 403
    visitor = client_for(None).get(f"/tournaments/{tid}/edit", follow_redirects=False)
    assert visitor.status_code == 303
    page = org.get(f"/tournaments/{tid}/edit")
    assert page.status_code == 200 and "Modify Test" in text(page)


def test_upcoming_tournaments_cannot_be_modified():
    organizer = make_user()
    with SessionLocal() as db:
        from app.services import auth, tournaments
        from app.services.tournaments import PlayerEntry

        user = auth.authenticate(db, organizer, "secret-pass-1")
        t = tournaments.create_tournament(
            db, created_by=user, name="Later", format="swiss", start_date="2099-01-01",
            rounds="3", players=[PlayerEntry("A"), PlayerEntry("B")],
        )
        tid = t.id
    r = client_for(organizer).get(f"/tournaments/{tid}/edit", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/tournaments/{tid}"


# ---------------------------------------------------------------- withdraw / reinstate

def test_withdrawn_player_is_not_paired_round_robin_opponent_gets_bye():
    organizer = make_user()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    leaver = players_of(tid)["Player 0"]

    r = client.post(f"/tournaments/{tid}/players/{leaver.id}/withdraw")
    assert "Player 0 has withdrawn and won't be paired from round 2 on." in text(r)
    pair(client, tid, 2)
    round_two = games(tid, 2)
    assert "Player 0" not in paired_names(tid, 2)
    assert len([g for g in round_two if not g.is_bye]) == 1
    assert len([g for g in round_two if g.is_bye]) == 1  # their opponent gets a bye

    page = text(client.get(f"/tournaments/{tid}"))
    assert "withdrawn</span>" in page  # still in the standings, marked
    with SessionLocal() as db:
        assert db.get(TournamentPlayer, leaver.id).withdrawn_after_round == 1


def test_reinstated_player_is_paired_again():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    leaver = players_of(tid)["Player 3"]
    client.post(f"/tournaments/{tid}/players/{leaver.id}/withdraw")
    pair(client, tid, 2)
    enter_all_results(client, tid, 2)
    assert "Player 3" not in paired_names(tid, 2)

    r = client.post(f"/tournaments/{tid}/players/{leaver.id}/reinstate")
    assert "Player 3 is back and will be paired from round 3." in text(r)
    pair(client, tid, 3)
    assert "Player 3" in paired_names(tid, 3)


def test_schackfyran_withdrawal_leaves_the_table_with_a_bye():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    client.post(f"/tournaments/{tid}/players/{players_of(tid)['Player 0'].id}/withdraw")
    pair(client, tid, 2)
    round_two = games(tid, 2)
    assert len(round_two) == 5 and sum(g.is_bye for g in round_two) == 1


# ---------------------------------------------------------------- editing

def test_rename_and_change_team():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    target = players_of(tid)["Player 2"]
    data = edit_form(tid)
    data[f"name_{target.id}"] = "Alva Lindqvist"
    data[f"team_{target.id}"] = "4B Ekskolan"
    data[f"rating_{target.id}"] = "1234"
    r = client.post(f"/tournaments/{tid}/players", data=data)
    assert "Saved changes to 1 player." in text(r)
    renamed = players_of(tid)["Alva Lindqvist"]
    assert (renamed.team, renamed.rating) == ("4B Ekskolan", 1234)
    assert "Alva Lindqvist" in text(client.get(f"/tournaments/{tid}"))  # games show new name


def test_invalid_edits_save_nothing_and_keep_what_was_typed():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    ps = players_of(tid)
    data = edit_form(tid)
    data[f"name_{ps['Player 1'].id}"] = "Renamed OK"
    data[f"team_{ps['Player 2'].id}"] = ""  # team required in Schackfyran
    r = client.post(f"/tournaments/{tid}/players", data=data)
    assert r.status_code == 422
    assert "every player needs a team" in text(r) and "Nothing was saved." in text(r)
    assert 'value="Renamed OK"' in text(r)  # typed value kept in the form
    assert "Renamed OK" not in players_of(tid)


def test_duplicate_name_in_same_team_rejected_different_team_allowed():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    ps = players_of(tid)
    a, b = ps["Player 0"], ps["Player 5"]  # both "Team 0"
    c = ps["Player 1"]  # "Team 1"

    data = edit_form(tid)
    data[f"name_{b.id}"] = a.name
    r = client.post(f"/tournaments/{tid}/players", data=data)
    assert "is listed twice" in text(r)

    data = edit_form(tid)
    data[f"name_{c.id}"] = a.name  # same name, other team: fine
    r = client.post(f"/tournaments/{tid}/players", data=data)
    assert "Saved changes to 1 player." in text(r)


# ---------------------------------------------------------------- late entries

def test_schackfyran_late_entry_is_seated_and_paired_without_redrawing_tables():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 9, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    tables_before = {p.name: (p.table, p.start_number) for p in players_of(tid).values()}

    r = client.post(
        f"/tournaments/{tid}/players/add", data={"name": "Sixten Late", "team": "Team 9"}
    )
    assert "Sixten Late has been added at table A." in text(r)
    assert "They join from round 2 with 0 points." in text(r)
    late = players_of(tid)["Sixten Late"]
    assert late.table == "A" and late.start_number == 10 and late.seed == 10

    pair(client, tid, 2)
    after = {p.name: (p.table, p.start_number) for p in players_of(tid).values()}
    assert all(after[n] == tables_before[n] for n in tables_before)  # nobody re-drawn
    assert "Sixten Late" in paired_names(tid, 2)
    assert not any(g.is_bye for g in games(tid, 2))  # 10 players now: no bye


def test_late_entry_prefers_the_odd_table_and_warns_when_full():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 7, rounds="3", boards_per_table="2")
    client = client_for(organizer)
    pair(client, tid, 1)  # 7 players, 2 boards per table -> tables of 4 and 3
    tables = {}
    for p in players_of(tid).values():
        tables.setdefault(p.table, []).append(p)
    odd = next(label for label, ps in tables.items() if len(ps) % 2)

    r = client.post(f"/tournaments/{tid}/players/add", data={"name": "First", "team": "X"})
    assert f"added at table {odd}." in text(r) and "extra board" not in text(r)

    # 2 boards seat 5 players (4 playing + 1 bye): tables of 4 + 4 take two more
    for name in ("Second", "Third"):
        r = client.post(f"/tournaments/{tid}/players/add", data={"name": name, "team": "X"})
        assert "Every table was full" not in text(r)
    # Now 5 + 5: the next player doesn't fit anywhere -> seated anyway, with a warning
    r = client.post(f"/tournaments/{tid}/players/add", data={"name": "Fourth", "team": "X"})
    assert "Every table was full" in text(r) and "extra board" in text(r)


def test_round_robin_late_entry_only_before_round_one():
    organizer = make_user()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    r = client.post(f"/tournaments/{tid}/players/add", data={"name": "Early Bird"})
    assert "Early Bird has been added." in text(r)
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert "can't be added to a round robin once round 1 has been paired" in page
    r = client.post(f"/tournaments/{tid}/players/add", data={"name": "Too Late"})
    assert r.status_code == 422 and "Too Late" not in players_of(tid)


def test_late_entry_validation():
    organizer = make_user()
    tid = make_tournament(organizer, "schackfyran", 6, rounds="3", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    r = client.post(f"/tournaments/{tid}/players/add", data={"name": "No Team"})
    assert r.status_code == 422 and "Every player needs a team." in text(r)
    assert 'value="No Team"' in text(r)  # kept for correcting
    duplicate = {"name": "Player 0", "team": "Team 0"}
    r = client.post(f"/tournaments/{tid}/players/add", data=duplicate)
    assert "already in the tournament" in text(r)


@pytest.mark.skipif(
    not Path(settings.bbppairings_path).is_file(), reason="Swiss engine only in the Docker image"
)
def test_swiss_withdrawal_and_late_entry():
    organizer = make_user()
    tid = make_tournament(organizer, "swiss", 8, rounds="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    client.post(f"/tournaments/{tid}/players/{players_of(tid)['Player 0'].id}/withdraw")
    client.post(f"/tournaments/{tid}/players/add", data={"name": "Late Swiss"})
    r = pair(client, tid, 2)
    assert r.status_code == 303
    names = paired_names(tid, 2)
    assert "Player 0" not in names and "Late Swiss" in names
    with SessionLocal() as db:
        assert db.get(Tournament, tid).status == "ongoing"
