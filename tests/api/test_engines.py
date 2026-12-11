"""Uploaded engines: admin-only management, and engine analysis on the analysis page."""

import html
import io
import os
import tarfile
import zipfile
from pathlib import Path

import pytest

from app.database import SessionLocal
from app.models import Engine, Role
from app.services import engines
from tests.api.test_rounds import client_for, make_user

FAKE_ENGINE = (Path(__file__).parent.parent / "fixtures" / "fake_engine.py").read_bytes()
runs_programs = pytest.mark.skipif(
    os.name == "nt", reason="starting uploaded engines is tested on Linux (the Docker image)"
)


def text(response) -> str:
    return html.unescape(response.text)


def upload(client, data: bytes, filename: str = "fakefish", name: str = ""):
    return client.post(
        "/admin/engines",
        data={"name": name},
        files={"file": (filename, data, "application/octet-stream")},
        follow_redirects=False,
    )


def installed() -> list[Engine]:
    with SessionLocal() as db:
        return engines.list_engines(db)


def remove_all():
    with SessionLocal() as db:
        for e in engines.list_engines(db):
            engines.delete_engine(db, e)


@pytest.fixture(autouse=True)
def _clean_engines():
    remove_all()
    yield
    remove_all()


# ---------------------------------------------------------------- access

def test_only_admins_can_manage_engines():
    player = client_for(make_user())
    assert player.get("/admin/engines").status_code == 403
    assert upload(player, FAKE_ENGINE).status_code == 403
    visitor = client_for(None).get("/admin/engines", follow_redirects=False)
    assert visitor.status_code == 303 and "/login" in visitor.headers["location"]
    admin = client_for(make_user(Role.ADMIN))
    assert admin.get("/admin/engines").status_code == 200


def test_admin_link_only_for_admins():
    assert 'href="/admin"' in client_for(make_user(Role.ADMIN)).get("/").text
    assert 'href="/admin"' not in client_for(make_user()).get("/").text


# ---------------------------------------------------------------- uploading

def test_rejects_files_that_are_not_engines():
    admin = client_for(make_user(Role.ADMIN))
    r = upload(admin, b"this is just text", "notes.txt")
    assert r.status_code == 422 and "did not start as a UCI chess engine" in text(r)
    assert installed() == []
    folder = engines.engines_dir()
    assert not folder.exists() or not any(folder.iterdir())  # nothing left behind


def test_rejects_empty_upload_and_archives_without_a_program():
    admin = client_for(make_user(Role.ADMIN))
    assert "Choose an engine file" in text(upload(admin, b""))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("README.txt", "no engine here")
    assert "No engine program found" in text(upload(admin, buffer.getvalue(), "engine.zip"))


def test_archive_extraction_picks_the_largest_program():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in (("stockfish/README.md", b"text"), ("stockfish/small", b"#!/bin/sh\n"),
                           ("stockfish/stockfish-x86-64", b"\x7fELF" + b"\0" * 100)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    name, data = engines._extract_program("stockfish.tar.gz", buffer.getvalue())
    assert name == "stockfish-x86-64" and data.startswith(b"\x7fELF")


@runs_programs
def test_upload_verifies_and_lists_the_engine():
    admin = client_for(make_user(Role.ADMIN))
    r = upload(admin, FAKE_ENGINE, "fakefish.py", name="Club engine")
    assert r.status_code == 303
    page = text(admin.get("/admin/engines"))
    assert "Club engine is installed (reports itself as FakeFish 1.0)" in page
    assert "Test Suite" in page
    (engine,) = installed()
    assert engines.engine_path(engine).is_file()


@runs_programs
def test_upload_from_a_zip_archive():
    admin = client_for(make_user(Role.ADMIN))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("fakefish/README.txt", "readme")
        z.writestr("fakefish/fakefish", FAKE_ENGINE)
    assert upload(admin, buffer.getvalue(), "fakefish.zip").status_code == 303
    (engine,) = installed()
    assert engine.name == "FakeFish 1.0"  # no name given: the engine's own name


@runs_programs
def test_remove_deletes_the_program():
    admin = client_for(make_user(Role.ADMIN))
    upload(admin, FAKE_ENGINE, "fakefish.py")
    (engine,) = installed()
    path = engines.engine_path(engine)
    r = admin.post(f"/admin/engines/{engine.id}/delete", follow_redirects=True)
    assert "FakeFish 1.0 has been removed." in text(r)
    assert installed() == [] and not path.exists()


# ---------------------------------------------------------------- analysis page

def test_analysis_page_shows_an_empty_board_without_a_game():
    visitor = client_for(None).get("/analysis", follow_redirects=False)
    assert visitor.status_code == 303 and visitor.headers["location"] == "/login?next=/analysis"
    page = text(client_for(make_user()).get("/analysis"))
    assert 'id="board"' in page and "Start position" in page
    assert "Load a game" in page and 'name="pgn"' in page


def test_engine_panel_states():
    player = client_for(make_user())
    assert "No engines installed yet." in text(player.get("/analysis"))
    admin_page = text(client_for(make_user(Role.ADMIN)).get("/analysis"))
    assert 'href="/admin/engines">Upload one' in admin_page


def test_running_an_engine_needs_login_and_an_existing_engine():
    body = {"engine_id": 999, "fen": "8/8/8/8/8/8/8/8 w - - 0 1"}
    assert client_for(None).post("/analysis/engine", json=body).status_code == 401
    assert client_for(make_user()).post("/analysis/engine", json=body).status_code == 404


@runs_programs
def test_players_can_choose_and_run_an_engine():
    upload(client_for(make_user(Role.ADMIN)), FAKE_ENGINE, "fakefish.py", name="Club engine")
    (engine,) = installed()
    player = client_for(make_user())
    page = text(player.get("/analysis?example=1"))
    assert f'<option value="{engine.id}">Club engine</option>' in page

    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    r = player.post("/analysis/engine", json={"engine_id": engine.id, "fen": start, "seconds": 0.2})
    assert r.status_code == 200
    data = r.json()
    (line,) = data["lines"]
    assert data["engine"] == "Club engine"
    assert line["score"] == "+0.31" and line["score_cp"] == 31 and line["mate"] is None
    # The fake engine plays the first legal move by UCI text: a2a3, then a7a5
    assert line["depth"] == 7 and line["pv_san"] == ["a3", "a5"]
    assert line["first_move_number"] == 1 and line["white_to_move"] is True

    # Black to move: score stays from White's point of view (+0.31 for the side to move = -0.31)
    after_e4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
    body = {"engine_id": engine.id, "fen": after_e4, "seconds": 0.2}
    r = player.post("/analysis/engine", json=body)
    assert r.json()["lines"][0]["score"] == "-0.31"


def stream_events(client, **params) -> tuple[int, list[dict]]:
    """GET the live analysis and parse its server-sent events."""
    import json

    r = client.get("/analysis/engine/stream", params=params, follow_redirects=False)
    if r.headers.get("content-type", "").startswith("application/json"):
        return r.status_code, [r.json()]
    events = [json.loads(chunk.removeprefix("data: "))
              for chunk in r.text.split("\n\n") if chunk.startswith("data: ")]
    return r.status_code, events


def test_live_analysis_needs_login_and_an_existing_engine():
    params = {"engine_id": 999, "fen": "8/8/8/8/8/8/8/8 w - - 0 1"}
    # Not logged in: the login gate sends a GET to the login page (or the route says 401)
    assert stream_events(client_for(None), **params)[0] in (303, 401)
    assert stream_events(client_for(make_user()), **params)[0] == 404


@runs_programs
def test_live_analysis_streams_lines_until_done():
    upload(client_for(make_user(Role.ADMIN)), FAKE_ENGINE, "fakefish.py", name="Club engine")
    (engine,) = installed()
    player = client_for(make_user())
    start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    status, events = stream_events(player, engine_id=engine.id, fen=start, seconds=0.2)
    assert status == 200 and events
    assert [e["done"] for e in events][-1] is True and not any(e["done"] for e in events[:-1])
    last = events[-1]
    assert last["engine"] == "Club engine"
    (line,) = last["lines"]
    assert line["score"] == "+0.31" and line["pv_san"] == ["a3", "a5"]

    mate = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"  # game over
    assert stream_events(player, engine_id=engine.id, fen=mate)[1] == [
        {"engine": "Club engine", "lines": [], "done": True}]
    bad = stream_events(player, engine_id=engine.id, fen="not a fen")[1]
    assert bad == [{"error": "That position is not valid.", "done": True}]


@runs_programs
def test_invalid_position_and_game_over():
    upload(client_for(make_user(Role.ADMIN)), FAKE_ENGINE, "fakefish.py")
    (engine,) = installed()
    player = client_for(make_user())
    r = player.post("/analysis/engine", json={"engine_id": engine.id, "fen": "not a fen"})
    assert r.status_code == 422 and "not valid" in r.json()["error"]
    mate = "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"  # fool's mate
    r = player.post("/analysis/engine", json={"engine_id": engine.id, "fen": mate})
    assert r.status_code == 200 and r.json()["lines"] == []


# ---------------------------------------------------------------- uploads turned off

@pytest.fixture
def uploads_off(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "engine_uploads", False)


def test_uploads_off_refuses_the_file_and_hides_the_form(uploads_off):
    admin = client_for(make_user(Role.ADMIN))
    r = upload(admin, FAKE_ENGINE, "fakefish.py")
    assert r.status_code == 403
    assert "Engine uploads are turned off on this server." in text(r)
    assert installed() == []
    page = text(admin.get("/admin/engines"))
    assert "Uploads are turned off" in page
    assert 'enctype="multipart/form-data"' not in page
    assert "scripts/add_engine.py" in page


def test_uploads_off_still_lets_admins_remove_engines(uploads_off, monkeypatch):
    monkeypatch.setattr(engines, "verify", lambda path: ("FakeFish 1.0", "Test Suite"))
    with SessionLocal() as db:
        engine = engines.add_engine(db, name="Old", filename="old", data=b"x", uploaded_by=None)
    admin = client_for(make_user(Role.ADMIN))
    r = admin.post(f"/admin/engines/{engine.id}/delete", follow_redirects=False)
    assert r.status_code == 303 and installed() == []


def test_script_adds_an_engine_from_stdin(monkeypatch, capsys):
    import io

    from scripts import add_engine

    monkeypatch.setattr(engines, "verify", lambda path: ("FakeFish 1.0", "Test Suite"))
    code = add_engine.main(["-", "--filename", "fakefish", "--name", "Club engine"],
                           stdin=io.BytesIO(FAKE_ENGINE))
    assert code == 0 and "Added 'Club engine'" in capsys.readouterr().out
    (engine,) = installed()
    assert engine.uploaded_by_id is None and engine.uci_name == "FakeFish 1.0"


def test_script_reports_a_bad_file(capsys):
    from scripts import add_engine

    assert add_engine.main(["/no/such/engine"]) == 1
    assert "Can't read" in capsys.readouterr().err
