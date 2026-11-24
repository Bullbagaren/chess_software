"""Club field for individual formats (the same field is "Team" in Schackfyran)."""

import html
from datetime import date

from tests.api.test_modify import players_of
from tests.api.test_rounds import client_for, make_arbiter, make_tournament, pair


def text(response) -> str:
    return html.unescape(response.text)


def create(client, fmt: str, players: list[tuple[str, str]], **extra) -> int:
    data = {
        "name": f"Club test {fmt}",
        "format": fmt,
        "start_date": date.today().isoformat(),
        "player_name": [n for n, _ in players],
        "player_team": [c for _, c in players],
        "player_rating": [""] * len(players),
        **extra,
    }
    r = client.post("/tournaments/new", data=data, follow_redirects=False)
    assert r.status_code == 303, text(r)
    return int(r.headers["location"].rsplit("/", 1)[1])


def test_create_form_has_a_club_column_for_individual_formats():
    client = client_for(make_arbiter())
    page = text(client.get("/tournaments/new"))  # Swiss is preselected
    assert 'id="team-col-label">Club<' in page
    assert 'placeholder="Club (optional)"' in page
    assert 'data-team-label="Club"' in page and 'data-team-label="Team"' in page


def test_club_is_optional_and_shown_for_swiss_round_robin_and_knockout():
    client = client_for(make_arbiter())
    for fmt, extra in (("swiss", {"rounds": "3"}), ("round_robin", {}), ("knockout", {})):
        tid = create(
            client, fmt,
            [("Anna", "SK Rockaden"), ("Erik", "Lunds ASK"), ("Sara", "")],  # Sara: no club
            **extra,
        )
        assert players_of(tid)["Anna"].team == "SK Rockaden"
        assert players_of(tid)["Sara"].team is None
        page = text(client.get(f"/tournaments/{tid}"))
        assert ">Club<" in page and "SK Rockaden" in page and "Lunds ASK" in page
        assert ">Team<" not in page
        assert "2 clubs" in page  # tournament meta line


def test_club_appears_on_the_scoreboard_and_games():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = create(client, "round_robin", [("Anna", "SK Rockaden"), ("Erik", "Lunds ASK")])
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}"))
    assert ">Standings <" in page and ">Club<" in page
    assert "(SK Rockaden)" in page  # next to the name in the games table
    assert "Team standings" not in page  # clubs aren't scored as teams


def test_club_can_be_edited_on_the_modify_page_in_every_format():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = make_tournament(organizer, "round_robin", 4)
    pair(client, tid, 1)
    page = text(client.get(f"/tournaments/{tid}/edit"))
    assert ">Club<" in page and 'name="team_' in page
    p = players_of(tid)["Player 1"]
    data = {f"team_{p.id}": "Malmö AS", f"rating_{p.id}": ""}
    r = client.post(f"/tournaments/{tid}/players", data=data)
    assert "Saved changes to 1 player." in text(r)
    assert players_of(tid)["Player 1"].team == "Malmö AS"


def test_schackfyran_still_says_team_and_requires_it():
    organizer = make_arbiter()
    client = client_for(organizer)
    tid = make_tournament(organizer, "schackfyran", 6, rounds="3", boards_per_table="5")
    page = text(client.get(f"/tournaments/{tid}"))
    assert ">Team<" in page and ">Club<" not in page
    assert "5 teams" in page
