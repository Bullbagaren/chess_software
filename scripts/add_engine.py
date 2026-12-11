"""Add a chess engine on the server itself (for when ENGINE_UPLOADS is off).

The engine is checked exactly as an upload on the Engines page would be. Examples:
    # from a file on the server, sent in through stdin ("-")
    docker compose exec -T app python scripts/add_engine.py - --filename sf.tar < sf.tar
    # from a file inside the container
    docker compose exec app python scripts/add_engine.py /app/data/stockfish --name "Stockfish 18"

The Linux x86-64 build is needed; the program itself or a .zip / .tar archive with it.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal  # noqa: E402
from app.services.engines import EngineError, add_engine  # noqa: E402


def main(argv: list[str] | None = None, stdin=None) -> int:
    parser = argparse.ArgumentParser(description="Add a chess engine.")
    parser.add_argument("file", help='the engine or an archive with it; "-" reads it from stdin')
    parser.add_argument("--filename", help="its file name when read from stdin (e.g. engine.zip)")
    parser.add_argument("--name", default="", help="name shown to players (default: its own)")
    args = parser.parse_args(argv)

    if args.file == "-":
        data = (stdin or sys.stdin.buffer).read()
        filename = args.filename or "engine"
    else:
        path = Path(args.file)
        try:
            data = path.read_bytes()
        except OSError as exc:
            print(f"Can't read {path}: {exc.strerror or exc}", file=sys.stderr)
            return 1
        filename = args.filename or path.name

    with SessionLocal() as db:
        try:
            engine = add_engine(db, name=args.name, filename=filename, data=data, uploaded_by=None)
        except EngineError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"Added {engine.name!r} (id {engine.id}"
              + (f", reports itself as {engine.uci_name}" if engine.uci_name else "") + ")")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
