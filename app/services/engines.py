"""Chess engines uploaded by admins, and running them for analysis.

Engines are not shipped with the app. An admin uploads a UCI engine (the program itself,
or a .zip / .tar archive containing it, like the official Stockfish downloads). It is
stored in the data volume and must answer the UCI handshake before it is accepted.

Security: an uploaded engine is a program this server runs, which is why only admins can
upload. Only upload engines from sources you trust.
"""

import asyncio
import hashlib
import io
import shutil
import stat
import tarfile
import uuid
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import chess
import chess.engine
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Engine, User

HANDSHAKE_TIMEOUT = 15  # seconds for the engine to answer "uci"
MIN_THINK_SECONDS, MAX_THINK_SECONDS = 0.1, 60.0
MAX_LINES = 3
ENGINE_OPTIONS = {"Threads": 1, "Hash": 64}  # modest defaults; several users share the CPU

_semaphore: asyncio.Semaphore | None = None


class EngineError(Exception):
    """Upload rejected or the engine failed. The message is shown to the user."""


def engines_dir() -> Path:
    return Path(settings.data_dir).resolve() / "engines"


def engine_path(engine: Engine) -> Path:
    return engines_dir() / engine.path


def list_engines(db: Session) -> list[Engine]:
    return list(db.scalars(select(Engine).order_by(Engine.name, Engine.id)))


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------

def _looks_executable(data: bytes) -> bool:
    """A native program (Linux ELF, Windows PE, macOS Mach-O) or a script with a #! line."""
    return data[:4] in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf") or data[:2] in (
        b"MZ", b"#!"
    )


def _extract_program(filename: str, data: bytes) -> tuple[str, bytes]:
    """The engine program from an upload: the file itself, or the program inside an archive.

    In an archive the largest file that looks like a program is used (Stockfish archives
    contain the engine plus a few small text files).
    """
    lower = filename.lower()
    candidates: list[tuple[str, bytes]] = []
    if lower.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    content = archive.read(info)
                    if _looks_executable(content):
                        candidates.append((Path(info.filename).name, content))
    elif lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for member in archive.getmembers():
                if member.isfile():
                    content = archive.extractfile(member).read()
                    if _looks_executable(content):
                        candidates.append((Path(member.name).name, content))
    else:
        return Path(filename).name or "engine", data

    if not candidates:
        raise EngineError("No engine program found in that archive.")
    return max(candidates, key=lambda c: len(c[1]))


def verify(path: Path) -> tuple[str, str]:
    """Run the UCI handshake. Returns (name, author) as reported by the engine."""
    try:
        engine = chess.engine.SimpleEngine.popen_uci(str(path), timeout=HANDSHAKE_TIMEOUT)
    except (OSError, chess.engine.EngineError, chess.engine.EngineTerminatedError,
            TimeoutError, ValueError) as exc:
        raise EngineError(
            "This file did not start as a UCI chess engine on this server. The server runs "
            "Linux x86-64, so upload the Linux build of the engine "
            f"(details: {type(exc).__name__}: {exc})."
        ) from exc
    try:
        return engine.id.get("name", ""), engine.id.get("author", "")
    finally:
        engine.quit()


def add_engine(
    db: Session, *, name: str, filename: str, data: bytes, uploaded_by: User | None
) -> Engine:
    """Store, verify and register an uploaded engine. Nothing is kept if it fails."""
    if not data:
        raise EngineError("Choose an engine file to upload.")
    if len(data) > settings.engine_max_upload_mb * 1024 * 1024:
        raise EngineError(f"That file is larger than {settings.engine_max_upload_mb} MB.")
    try:
        program_name, program = _extract_program(filename, data)
    except (zipfile.BadZipFile, tarfile.TarError) as exc:
        raise EngineError("That archive could not be opened.") from exc

    folder = engines_dir() / uuid.uuid4().hex
    safe_name = "".join(c for c in program_name if c.isalnum() or c in "._-") or "engine"
    target = folder / safe_name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target.write_bytes(program)
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError as exc:  # disk full, no permission, ...
        shutil.rmtree(folder, ignore_errors=True)
        raise EngineError(
            f"The engine could not be saved on the server ({exc.strerror or exc})."
        ) from exc
    try:
        uci_name, uci_author = verify(target)
    except EngineError:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    engine = Engine(
        name=(name.strip() or uci_name or safe_name)[:100],
        uci_name=uci_name[:200],
        uci_author=uci_author[:200],
        path=str(target.relative_to(engines_dir()).as_posix()),
        size_bytes=len(program),
        sha256=hashlib.sha256(program).hexdigest(),
        uploaded_by_id=uploaded_by.id if uploaded_by else None,  # None: added by script
    )
    db.add(engine)
    db.commit()
    db.refresh(engine)
    return engine


def delete_engine(db: Session, engine: Engine) -> None:
    folder = engine_path(engine).parent
    db.delete(engine)
    db.commit()
    if folder.resolve().is_relative_to(engines_dir()) and folder != engines_dir():
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

@dataclass
class Line:
    score: str  # from White's point of view: "+0.31", "-1.20", "#3", "#-2"
    score_cp: int | None  # centipawns from White's view (None for mate)
    mate: int | None  # moves to mate from White's view (+ White mates, - Black mates)
    depth: int
    pv_san: list[str]  # the line in SAN, starting from the analysed position
    first_move_number: int
    white_to_move: bool


def _semaphore_for_loop() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(max(1, settings.engine_max_concurrent))
    return _semaphore


def _format_score(score: chess.engine.PovScore) -> tuple[str, int | None, int | None]:
    white = score.white()
    mate = white.mate()
    if mate is not None:
        return (f"#{mate}" if mate > 0 else f"#-{abs(mate)}"), None, mate
    cp = white.score()
    return f"{cp / 100:+.2f}", cp, None


def _prepare(engine: Engine, fen: str, seconds: float, lines: int):
    """Check the request: (board, seconds, lines, program path)."""
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise EngineError("That position is not valid.") from exc
    seconds = min(max(seconds, MIN_THINK_SECONDS), MAX_THINK_SECONDS)
    lines = min(max(lines, 1), MAX_LINES)
    path = engine_path(engine)
    if not path.is_file():
        raise EngineError(
            f"The program for {engine.name} is missing — ask an admin to upload it again."
        )
    return board, seconds, lines, path


async def _start(engine: Engine, path: Path):
    """Start the engine program and set the shared options. Returns (transport, protocol)."""
    try:
        transport, uci = await asyncio.wait_for(
            chess.engine.popen_uci(str(path)), timeout=HANDSHAKE_TIMEOUT
        )
    except (OSError, chess.engine.EngineError, TimeoutError) as exc:
        raise EngineError(f"{engine.name} could not be started.") from exc
    options = {k: v for k, v in ENGINE_OPTIONS.items() if k in uci.options}
    if options:
        await uci.configure(options)
    return transport, uci


async def _stop(transport, uci) -> None:
    try:
        await asyncio.wait_for(uci.quit(), timeout=5)
    except BaseException:  # noqa: BLE001 — also when cancelled: make sure the process is gone
        transport.close()


def _to_lines(board: chess.Board, infos) -> list[Line]:
    result = []
    for info in infos:
        if "score" not in info:
            continue
        text, cp, mate = _format_score(info["score"])
        line_board = board.copy()
        san = []
        for move in info.get("pv", [])[:12]:
            if move not in line_board.legal_moves:
                break
            san.append(line_board.san(move))
            line_board.push(move)
        result.append(
            Line(text, cp, mate, info.get("depth", 0), san, board.fullmove_number,
                 board.turn == chess.WHITE)
        )
    return result


async def analyse(engine: Engine, fen: str, seconds: float, lines: int = 1) -> list[Line]:
    """Analyse one position. At most ENGINE_MAX_CONCURRENT engines run at a time."""
    board, seconds, lines, path = _prepare(engine, fen, seconds, lines)
    if board.is_game_over():
        return []

    async with _semaphore_for_loop():
        transport, uci = await _start(engine, path)
        try:
            infos = await asyncio.wait_for(
                uci.analyse(board, chess.engine.Limit(time=seconds), multipv=lines),
                timeout=seconds + 15,
            )
        except (chess.engine.EngineError, chess.engine.EngineTerminatedError, TimeoutError) as exc:
            raise EngineError(f"{engine.name} stopped unexpectedly.") from exc
        finally:
            await _stop(transport, uci)
    return _to_lines(board, infos if isinstance(infos, list) else [infos])


STREAM_INTERVAL = 0.25  # seconds between updates sent to the browser


async def analyse_stream(
    engine: Engine, fen: str, seconds: float, lines: int = 1
) -> AsyncIterator[tuple[list[Line], bool]]:
    """Analyse one position and yield the lines as the engine deepens its search:
    (lines, done) at most every STREAM_INTERVAL seconds, and once more with done=True
    when the time is up. Stopping the iteration early (the browser went to another
    position) stops the engine. At most ENGINE_MAX_CONCURRENT engines run at a time.
    """
    board, seconds, lines, path = _prepare(engine, fen, seconds, lines)
    if board.is_game_over():
        yield [], True
        return

    async with _semaphore_for_loop():
        transport, uci = await _start(engine, path)
        try:
            analysis = await uci.analysis(
                board, chess.engine.Limit(time=seconds), multipv=lines
            )
            last_sent, last_key = 0.0, None
            loop = asyncio.get_running_loop()
            with analysis:
                async for _info in analysis:
                    current = _to_lines(board, analysis.multipv)
                    if not current:
                        continue
                    key = [(line.score, line.depth, line.pv_san) for line in current]
                    if key != last_key and loop.time() - last_sent >= STREAM_INTERVAL:
                        yield current, False
                        last_sent, last_key = loop.time(), key
                yield _to_lines(board, analysis.multipv), True
        except (chess.engine.EngineError, chess.engine.EngineTerminatedError) as exc:
            raise EngineError(f"{engine.name} stopped unexpectedly.") from exc
        finally:
            await _stop(transport, uci)
