"""Modify page: withdraw / reinstate, edit players, late entries."""

import html
from datetime import date, timedelta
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
    make_arbiter,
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
    organizer, other = make_arbiter(), make_user()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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
    organizer = make_arbiter()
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


# ---------------------------------------------------------------- names: Schackfyran only

def test_names_are_read_only_outside_schackfyran():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert 'name="name_' not in page and "Names can only be changed in Schackfyran." in page

    p = players_of(tid)["Player 1"]
    sneaky = {f"name_{p.id}": "Sneaky", f"rating_{p.id}": ""}
    r = client.post(f"/tournaments/{tid}/players", data=sneaky)
    assert r.status_code == 422 and "names can only be changed in Schackfyran" in text(r)
    assert "Sneaky" not in players_of(tid)

    r = client.post(f"/tournaments/{tid}/players", data={f"rating_{p.id}": "1777"})
    assert "Saved changes to 1 player." in text(r)
    assert players_of(tid)["Player 1"].rating == 1777  # ratings stay editable


# ---------------------------------------------------------------- boards per table

def table_sizes(tid) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for p in players_of(tid).values():
        if p.table and p.withdrawn_after_round is None:
            sizes[p.table] = sizes.get(p.table, 0) + 1
    return sizes


def test_boards_can_differ_per_table():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 16, rounds="3", boards_per_table="4")
    client = client_for(organizer)
    pair(client, tid, 1)  # 16 players, 4 boards -> tables A and B with 8 each
    assert table_sizes(tid) == {"A": 8, "B": 8}
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert 'name="boards_A"' in page and 'name="boards_B"' in page

    r = client.post(f"/tournaments/{tid}/tables",
                    data={"default_boards": "4", "boards_A": "6", "boards_B": "4"})
    assert "Saved the number of boards per table." in text(r)
    with SessionLocal() as db:
        t = get_tournament(db, tid)
        assert t.table_boards == {"A": 6, "B": 4}
        assert t.table_layout == [("A", 6), ("B", 4)]  # every table keeps its own number

    # Late entries go where there is room: B is full (8 players, 4 boards; a 9th would sit
    # out on a bye, which still fits), A has 2 spare boards
    for i in range(4):
        client.post(f"/tournaments/{tid}/players/add", data={"name": f"Late {i}", "team": "Z"})
    sizes = table_sizes(tid)
    assert sizes["A"] + sizes["B"] == 20 and sizes["B"] <= 9


def test_fewer_boards_than_needed_gives_a_warning():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 16, rounds="3", boards_per_table="4")
    client = client_for(organizer)
    pair(client, tid, 1)
    r = client.post(f"/tournaments/{tid}/tables",
                    data={"default_boards": "4", "boards_A": "3", "boards_B": "4"})
    assert "Table A has 8 players but only 3 boards (7 players at most)." in text(r)
    assert "1 board short" in text(client.get(f"/tournaments/{tid}/edit"))


def test_invalid_board_numbers_save_nothing():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 16, rounds="3", boards_per_table="4")
    client = client_for(organizer)
    pair(client, tid, 1)
    r = client.post(f"/tournaments/{tid}/tables",
                    data={"default_boards": "4", "boards_A": "9", "boards_B": "0"})
    assert r.status_code == 422 and "Table B: enter a number of boards" in text(r)
    with SessionLocal() as db:
        assert get_tournament(db, tid).table_boards == {"A": 4, "B": 4}


def test_default_boards_before_round_one_is_used_for_the_draw():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "schackfyran", 12, rounds="3", boards_per_table="6")
    client = client_for(organizer)
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert "for the draw if no tables are listed" in page
    client.post(f"/tournaments/{tid}/tables", data={"default_boards": "3"})
    pair(client, tid, 1)
    assert sorted(table_sizes(tid).values()) == [6, 6]  # 3 boards -> two tables of 6


def test_tables_section_only_for_schackfyran():
    organizer = make_arbiter()
    tid = make_tournament(organizer, "round_robin", 4)
    client = client_for(organizer)
    pair(client, tid, 1)
    assert 'id="tables"' not in client.get(f"/tournaments/{tid}/edit").text
    r = client.post(f"/tournaments/{tid}/tables", data={"default_boards": "3"})
    assert r.status_code == 404


# ---------------------------------------------------------------- hall layout before the draw

def create_schackfyran(client, n: int, tables="2", boards="", start=None, rounds="3"):
    """The create form asks for the number of tables; boards per table is optional."""
    data = {
        "name": "Hall test",
        "format": "schackfyran",
        "start_date": (start or date.today()).isoformat(),
        "rounds": rounds,
        "table_count": tables,
        "boards_per_table": boards,
        "player_name": [f"Elev {i}" for i in range(n)],
        "player_team": [f"Klass {i % 6}" for i in range(n)],
        "player_rating": [""] * n,
    }
    return client.post("/tournaments/new", data=data, follow_redirects=False)


def created_id(r) -> int:
    assert r.status_code == 303, r.text
    return int(r.headers["location"].rsplit("/", 1)[1])


def set_layout(client, tid: int, layout: list[tuple[str, str]], default="5"):
    data = {"default_boards": default, "table_label": [label for label, _ in layout],
            "table_boards": [b for _, b in layout]}
    return client.post(f"/tournaments/{tid}/tables", data=data)


def test_create_asks_for_the_number_of_tables_and_the_draw_uses_them_all():
    organizer = make_arbiter()
    client = client_for(organizer)
    page = text(client.get("/tournaments/new"))
    assert 'name="table_count"' in page and "data-table-layout" not in page
    tid = created_id(create_schackfyran(client, 30, tables="4"))
    with SessionLocal() as db:
        # 15 boards needed over 4 tables: 4 boards each, labelled A-D
        assert get_tournament(db, tid).table_layout == [("A", 4), ("B", 4), ("C", 4), ("D", 4)]
        assert get_tournament(db, tid).boards_per_table == 4
    pair(client, tid, 1)
    sizes = table_sizes(tid)
    assert set(sizes) == {"A", "B", "C", "D"} and sum(sizes.values()) == 30
    assert max(sizes.values()) - min(sizes.values()) <= 2


def test_create_with_boards_per_table_given():
    client = client_for(make_arbiter())
    tid = created_id(create_schackfyran(client, 20, tables="2", boards="7"))
    with SessionLocal() as db:
        assert get_tournament(db, tid).table_layout == [("A", 7), ("B", 7)]
    pair(client, tid, 1)
    assert sorted(table_sizes(tid).values()) == [10, 10]


def test_create_table_count_errors():
    client = client_for(make_arbiter())
    for tables, boards, rounds, message in (
        ("", "", "3", "How many tables are there?"),
        ("0", "", "3", "Between 1 and 200 tables."),
        ("11", "", "3", "20 players fill at most 10 tables."),
        ("4", "", "5", "With 5 rounds every table needs at least 6 players, but 4 tables would "
                       "get only 4. Use at most 3 tables for 20 players."),
        ("2", "4", "3", "20 players need 10 boards, but the tables have 8."),
    ):
        r = create_schackfyran(client, 20, tables=tables, boards=boards, rounds=rounds)
        assert r.status_code == 422 and message in text(r), tables
        assert f'value="{tables}"' in text(r)  # what was typed is kept
    # 5 tables of 4 players is just enough for 3 rounds
    assert create_schackfyran(client, 20, tables="5", rounds="3").status_code == 303


def test_hall_layout_can_be_changed_on_the_modify_page_before_round_one():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = created_id(create_schackfyran(client, 24, tables="2"))
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert "data-table-layout" in page and "Save tables" in page
    assert 'value="A"' in page and 'value="B"' in page  # the tables from the create form

    r = set_layout(client, tid, [("A", "4"), ("B", "4"), ("C", "3"), ("D", "3")])
    assert "Saved 4 tables with 14 boards" in text(r)
    pair(client, tid, 1)
    boards = {"A": 4, "B": 4, "C": 3, "D": 3}
    sizes = table_sizes(tid)
    assert set(sizes) == set(boards)  # every table is used
    assert all(size // 2 <= boards[label] for label, size in sizes.items())

    # After the draw the layout editor is replaced by per-table boards
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert "data-table-layout" not in page and 'name="boards_A"' in page


def test_numbered_tables_work_too():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = created_id(create_schackfyran(client, 20))
    set_layout(client, tid, [("1", "5"), ("2", "5")])
    pair(client, tid, 1)
    assert set(table_sizes(tid)) == {"1", "2"}


def test_layout_errors_save_nothing():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = created_id(create_schackfyran(client, 20, tables="2", boards="6"))
    for bad, message in (
        ({"table_label": ["A", "a"], "table_boards": ["6", "6"]}, "Table A is listed twice."),
        ({"table_label": ["A-1"], "table_boards": ["6"]}, "use letters or digits"),
        ({"table_label": ["A"], "table_boards": ["0"]}, "enter 1–200 boards"),
        ({"table_label": ["A"], "table_boards": ["5"]}, "20 players need 10 boards"),
    ):
        r = client.post(f"/tournaments/{tid}/tables", data={"default_boards": "5", **bad})
        assert r.status_code == 422 and message in text(r), message
    with SessionLocal() as db:
        assert get_tournament(db, tid).table_layout == [("A", 6), ("B", 6)]


def test_empty_layout_means_equal_tables_from_the_default():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = created_id(create_schackfyran(client, 20, tables="2", boards="6"))
    r = client.post(f"/tournaments/{tid}/tables", data={"default_boards": "5"})
    assert "No table layout" in text(r)
    pair(client, tid, 1)
    assert sorted(table_sizes(tid).values()) == [10, 10]  # 5 boards -> two tables of 10


def test_upcoming_tournament_becomes_ongoing_on_its_start_date():
    organizer = make_arbiter()
    client = client_for(organizer)
    r = create_schackfyran(client, 10, start=date.today() + timedelta(days=3))
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    with SessionLocal() as db:
        t = db.get(Tournament, tid)
        assert t.status == "upcoming"
        t.start_date = date.today()  # the event day arrives
        db.commit()
    assert client.get(f"/tournaments/{tid}/edit").status_code == 200  # modifiable on the day
    with SessionLocal() as db:
        assert db.get(Tournament, tid).status == "ongoing"


def test_late_entry_plays_their_first_round_instead_of_getting_the_bye():
    organizer = make_arbiter()
    # 10 players on one table: no bye in round 1; the late entry makes it 11
    tid = make_tournament(organizer, "schackfyran", 10, rounds="4", boards_per_table="5")
    client = client_for(organizer)
    pair(client, tid, 1)
    enter_all_results(client, tid, 1)
    client.post(f"/tournaments/{tid}/players/add", data={"name": "Lena Late", "team": "Team 9"})
    late_id = players_of(tid)["Lena Late"].id

    pair(client, tid, 2)
    round2 = games(tid, 2)
    (bye,) = [g for g in round2 if g.is_bye]
    assert bye.white_id != late_id
    assert any(late_id in (g.white_id, g.black_id) for g in round2 if not g.is_bye)
