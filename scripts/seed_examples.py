"""Add (or remove) example tournaments so the tournament pages have something to show.

    docker compose exec app python scripts/seed_examples.py           # add examples
    docker compose exec app python scripts/seed_examples.py --remove  # delete them again

Only tournaments whose name is in EXAMPLES below are ever removed.
"""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.models import Tournament, TournamentPlayer, TournamentStatus, User  # noqa: E402

today = date.today()

EXAMPLES = [
    {
        "name": "Winter Rapid Open (example)",
        "format": "swiss",
        "status": TournamentStatus.ONGOING,
        "time_control": "15+10",
        "location": "Community hall",
        "start_date": today - timedelta(days=1),
        "end_date": today + timedelta(days=1),
        "rounds": 7,
        "players": [("Anna Berg", 1912), ("Erik Lund", 1874), ("example", 1650), ("Sara Holm", 1788),
                    ("Jonas Ek", 1702), ("Maja Nord", None), ("Leo Strand", 1590), ("Ida Falk", 1533)],
    },
    {
        "name": "Spring Blitz Cup (example)",
        "format": "knockout",
        "status": TournamentStatus.UPCOMING,
        "time_control": "3+2",
        "location": "Chess club",
        "start_date": today + timedelta(days=24),
        "end_date": None,
        "rounds": 3,
        "players": [("Anna Berg", 1950), ("Erik Lund", 1890), ("Sara Holm", 1820), ("Jonas Ek", 1740),
                    ("Leo Strand", 1600), ("Ida Falk", 1580), ("Nils Dahl", None), ("Elsa Ström", None)],
    },
    {
        "name": "Club Championship 2026 (example)",
        "format": "round_robin",
        "status": TournamentStatus.FINISHED,
        "time_control": "90+30",
        "location": "Chess club",
        "start_date": today - timedelta(days=75),
        "end_date": today - timedelta(days=40),
        "rounds": 5,
        "players": [("Anna Berg", 1905), ("Erik Lund", 1880), ("Sara Holm", 1795),
                    ("example", 1640), ("Jonas Ek", 1710), ("Maja Nord", 1555)],
    },
    {
        "name": "Autumn Swiss (example)",
        "format": "swiss",
        "status": TournamentStatus.FINISHED,
        "time_control": "60+30",
        "location": None,
        "start_date": today - timedelta(days=150),
        "end_date": today - timedelta(days=148),
        "rounds": 5,
        "players": [("Erik Lund", 1860), ("Sara Holm", 1780), ("Jonas Ek", 1700), ("example", 1610),
                    ("Leo Strand", 1585), ("Ida Falk", 1520), ("Nils Dahl", 1480), ("Elsa Ström", None),
                    ("Maja Nord", 1540), ("Anna Berg", 1890)],
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remove", action="store_true", help="delete the example tournaments")
    args = parser.parse_args()
    names = [e["name"] for e in EXAMPLES]

    with SessionLocal() as db:
        existing = db.scalars(select(Tournament).where(Tournament.name.in_(names))).all()

        if args.remove:
            for t in existing:
                db.delete(t)
            db.commit()
            print(f"Removed {len(existing)} example tournament(s).")
            return 0

        if existing:
            print("Example tournaments already exist — nothing added. Use --remove first to reset.")
            return 0

        users = {u.username.lower(): u.id for u in db.scalars(select(User))}
        for e in EXAMPLES:
            ranked = sorted(enumerate(e["players"]), key=lambda p: (p[1][1] is None, -(p[1][1] or 0), p[0]))
            db.add(Tournament(
                name=e["name"], format=e["format"], status=e["status"], time_control=e["time_control"],
                location=e["location"], start_date=e["start_date"], end_date=e["end_date"], rounds=e["rounds"],
                players=[
                    TournamentPlayer(name=n, rating=r, seed=seed, user_id=users.get(n.lower()))
                    for seed, (_, (n, r)) in enumerate(ranked, start=1)
                ],
            ))
        db.commit()
        print(f"Added {len(EXAMPLES)} example tournaments.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
