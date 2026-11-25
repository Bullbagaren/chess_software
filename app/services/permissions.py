"""Who may do what. Every page and action asks these functions.

  admin    engines, user accounts, and everything tournament-related
  arbiter      everything tournament-related (create, edit, pair, results, remove) — no accounts
  functionary  like a player, plus entering results by scanning the printed QR codes
  player       view tournaments and standings, use the analysis board — no changes
"""

from app.models import Role, User


def _role(user: User | None) -> str | None:
    if user is None or not user.is_active:
        return None
    return user.role


def can_manage_tournaments(user: User | None) -> bool:
    """Create, modify, pair, enter results and remove tournaments."""
    return _role(user) in (Role.ADMIN, Role.ARBITER)


def can_scan_results(user: User | None) -> bool:
    """Enter results by scanning the QR codes on printed pairing slips."""
    return _role(user) in (Role.ADMIN, Role.ARBITER, Role.FUNCTIONARY)


def can_manage_users(user: User | None) -> bool:
    """Create, change, and remove user accounts."""
    return _role(user) == Role.ADMIN


def can_manage_engines(user: User | None) -> bool:
    """Upload and remove chess engines."""
    return _role(user) == Role.ADMIN


ROLE_DESCRIPTIONS = {
    Role.ADMIN: "Engines, user accounts and everything in tournaments",
    Role.ARBITER: "Everything in tournaments: create, edit, pair, results, remove",
    Role.FUNCTIONARY: "Scans results from the printed pairing slips; otherwise like a player",
    Role.PLAYER: "Views tournaments and standings; can't change anything",
}
