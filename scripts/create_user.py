"""Create a user from the command line.

Examples (inside the container):
    docker compose exec app python scripts/create_user.py --username alice --email alice@example.com
    docker compose exec app python scripts/create_user.py --username boss --email boss@example.com --role admin

The password is asked for interactively unless --password is given.
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal  # noqa: E402
from app.models import Role  # noqa: E402
from app.services.auth import RegistrationError, create_user  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a user account.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", help="omit to be prompted (safer: not stored in shell history)")
    parser.add_argument("--role", choices=[r.value for r in Role], default=Role.PLAYER.value)
    parser.add_argument("--fide-id")
    parser.add_argument("--lichess")
    parser.add_argument("--chesscom")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Password: ")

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
