"""Create a user from the command line, e.g. the first admin before the server is reachable.

First admin on a public server (before the first `up`; the database is set up if needed):
    docker compose -f docker-compose.yml -f docker-compose.server.yml run --rm app \\
        python scripts/create_user.py --username boss --email boss@example.com --role admin

More users on a running server:
    docker compose exec app python scripts/create_user.py --username alice --email alice@example.com

The password is asked for (twice) unless --password is given. In Git Bash on Windows, put
`winpty` in front of `docker` if the password prompt doesn't appear.
"""

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.database import SessionLocal  # noqa: E402
from app.models import Role  # noqa: E402
from app.services.auth import RegistrationError, create_user  # noqa: E402


def migrate() -> None:
    """Bring the database up to date, so this works before the server has ever started."""
    from alembic.config import Config

    from alembic import command

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


def ask_password() -> str | None:
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Password again: "):
        print("  password: The passwords don't match.", file=sys.stderr)
        return None
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a user account.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--password", help="omit to be prompted (safer: not stored in shell history)"
    )
    parser.add_argument("--role", choices=[r.value for r in Role], default=Role.PLAYER.value)
    parser.add_argument("--fide-id")
    parser.add_argument("--lichess")
    parser.add_argument("--chesscom")
    parser.add_argument(
        "--no-migrate", action="store_true", help="don't update the database schema first"
    )
    args = parser.parse_args(argv)

    if not args.no_migrate:
        migrate()

    password = args.password or ask_password()
    if password is None:
        return 1

    with SessionLocal() as db:
        try:
            user = create_user(
                db,
                username=args.username,
                email=args.email,
                password=password,
                role=Role(args.role),
                fide_id=args.fide_id,
                lichess_username=args.lichess,
                chesscom_username=args.chesscom,
            )
        except RegistrationError as exc:
            for field, message in exc.errors.items():
                print(f"  {field}: {message}", file=sys.stderr)
            return 1

    print(f"Created user {user.username!r} (id {user.id}, role {user.role})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
