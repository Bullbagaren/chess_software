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
