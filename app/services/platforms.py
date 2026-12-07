"""Lichess and Chess.com accounts linked to a user: reading what was typed, checking the
format, and looking the account up on the platform itself.

What people may type in the field:
  - the username:                    MagnusCarlsen
  - with an @:                       @MagnusCarlsen
  - a link to the profile:           https://lichess.org/@/MagnusCarlsen
                                     https://www.chess.com/member/MagnusCarlsen

Format rules (the lookup is the final word; these only catch typing mistakes):
  Lichess     2–30 characters: letters, digits, _ and -. New accounts are 2–20 and
              start with a letter; older accounts may have up to 30 characters.
  Chess.com   3–25 characters: letters, digits, _ and -, starting and ending with a
              letter or digit.

The lookup uses the platforms' public APIs (no login needed). When the platform can't be
reached (no internet, rate limited), the name is saved as typed with a note, so saving
your details never depends on another website being up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.config import settings

LOOKUP_TIMEOUT = 5.0  # seconds
# A generic client name: no personal details are sent to the platforms
USER_AGENT = "chess-software (self-hosted club server)"


@dataclass(frozen=True)
class Platform:
    key: str  # "lichess" / "chesscom"
    label: str  # "Lichess" / "Chess.com"
    field: str  # form field and User column
    name_re: re.Pattern[str]
    rules: str  # shown when the format is wrong
    profile_re: re.Pattern[str]  # a pasted profile link -> the username


LICHESS = Platform(
    key="lichess",
    label="Lichess",
    field="lichess_username",
    name_re=re.compile(r"^[A-Za-z0-9_-]{2,30}$"),
    rules="2–30 characters: letters, digits, _ and -",
    profile_re=re.compile(
        r"^(?:https?://)?(?:[a-z]{2}\.)?(?:www\.)?lichess\.org/@/(?P<name>[^/?#\s]+)", re.I
    ),
)
CHESSCOM = Platform(
    key="chesscom",
    label="Chess.com",
    field="chesscom_username",
    name_re=re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{1,23})[A-Za-z0-9]$"),
    rules="3–25 characters: letters, digits, _ and -, starting and ending with a letter or digit",
    profile_re=re.compile(
        r"^(?:https?://)?(?:www\.)?chess\.com/(?:[a-z]{2}/)?(?:member|players)/(?P<name>[^/?#\s]+)",
        re.I,
    ),
)
PLATFORMS = (LICHESS, CHESSCOM)


class PlatformNameError(ValueError):
    """The name can't be linked. The message is shown under the field."""


def extract_name(platform: Platform, raw: str) -> str:
    """The username from what was typed: the name itself, "@name", or a profile link."""
    text = raw.strip()
    if match := platform.profile_re.match(text):
        return match["name"]
    return text.removeprefix("@").strip()


def check_format(platform: Platform, name: str) -> None:
    if not platform.name_re.match(name):
        raise PlatformNameError(
            f"That doesn't look like a {platform.label} username ({platform.rules})."
        )


# ---------------------------------------------------------------------------
# Looking the account up
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Lookup:
    status: str  # "found", "missing", "closed" or "unknown" (couldn't check)
    name: str | None = None  # the name as the platform writes it (its capitals)


def _fetch_json(url: str) -> tuple[int, dict | None]:
    """GET a JSON document: (HTTP status, data). Raises httpx.HTTPError when unreachable."""
    response = httpx.get(
        url, timeout=LOOKUP_TIMEOUT, follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        data = response.json() if response.content else None
    except ValueError:
        data = None
    return response.status_code, data if isinstance(data, dict) else None


def lookup(platform: Platform, name: str) -> Lookup:
    """Ask the platform whether the account exists. Never raises."""
    if not settings.platform_lookup:
        return Lookup("unknown")
    try:
        if platform is LICHESS:
            status, data = _fetch_json(f"https://lichess.org/api/user/{quote(name)}")
            if status == 404:
                return Lookup("missing")
            if status == 200 and data:
                if data.get("disabled") or data.get("closed"):
                    return Lookup("closed", data.get("username"))
                return Lookup("found", data.get("username") or name)
        else:
            status, data = _fetch_json(f"https://api.chess.com/pub/player/{quote(name.lower())}")
            if status in (404, 410):
                return Lookup("missing")
            if status == 200 and data:
                # The API gives the name in lower case; the profile link keeps the capitals
                url = str(data.get("url") or "")
                shown = url.rstrip("/").rsplit("/", 1)[-1] if "/member/" in url else None
                found = shown if shown and shown.lower() == name.lower() else data.get("username")
                if str(data.get("status", "")).startswith("closed"):
                    return Lookup("closed", found)
                return Lookup("found", found or name)
    except httpx.HTTPError:
        pass
    return Lookup("unknown")  # rate limited, server error, no internet, ...


# ---------------------------------------------------------------------------
# Used by registration and the account page
# ---------------------------------------------------------------------------

@dataclass
class Resolved:
    values: dict[str, str | None]  # field -> name to store (None = not linked)
    errors: dict[str, str]  # field -> message
    notes: list[str]  # shown after saving, e.g. "Lichess couldn't be reached ..."


def resolve(db, raw: dict[str, str | None], *, current=None) -> Resolved:
    """Read, check and look up the typed Lichess / Chess.com names.

    `raw` maps field -> what was typed. `current` is the user being edited (None when a
    new account is created); a name that didn't change isn't looked up again, and isn't
    reported as taken by its own account.
    """
    from sqlalchemy import func, select

    from app.models import User

    result = Resolved({}, {}, [])
    for platform in PLATFORMS:
        typed = raw.get(platform.field) or ""
        name = extract_name(platform, typed)
        if not name:
            result.values[platform.field] = None
            continue
        try:
            check_format(platform, name)
        except PlatformNameError as exc:
            result.errors[platform.field] = str(exc)
            continue

        column = getattr(User, platform.field)
        taken = select(User.id).where(func.lower(column) == name.lower())
        if current is not None:
            taken = taken.where(User.id != current.id)
        if db.scalar(taken.limit(1)):
            result.errors[platform.field] = (
                f"Another account here is already linked to the {platform.label} account {name}."
            )
            continue

        unchanged = current is not None and (getattr(current, platform.field) or "").lower() == name.lower()
        if unchanged:
            result.values[platform.field] = getattr(current, platform.field)
            continue

        found = lookup(platform, name)
        if found.status == "missing":
            result.errors[platform.field] = f"There is no {platform.label} account called {name}."
        elif found.status == "closed":
            result.errors[platform.field] = (
                f"The {platform.label} account {found.name or name} is closed."
            )
        else:
            result.values[platform.field] = found.name or name
            if found.status == "unknown" and settings.platform_lookup:
                result.notes.append(
                    f"{platform.label} couldn't be reached to check {name}; "
                    "it was saved as typed."
                )
    return result
