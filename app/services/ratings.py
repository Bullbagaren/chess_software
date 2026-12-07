"""Rating history for the dashboard: the user's linked Lichess, Chess.com and FIDE accounts.

The platforms are asked at the same time; one that fails doesn't hide the others, and
the reason is returned as a short message for the page.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app.integrations import chesscom, fide, lichess, ssf
from app.integrations.base import AccountNotFound, History, PlatformUnavailable

log = logging.getLogger(__name__)


@dataclass
class RatingHistory:
    series: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


def linked_accounts(user) -> list[tuple[str, str, str]]:
    """(platform key, label, name/ID) for every account the user linked."""
    accounts = []
    if user.lichess_username:
        accounts.append(("lichess", "Lichess", user.lichess_username))
    if user.chesscom_username:
        accounts.append(("chesscom", "Chess.com", user.chesscom_username))
    if user.fide_id:
        accounts.append(("fide", "FIDE/SSF", user.fide_id))
    return accounts


async def fide_history(fide_id: str) -> History | list[dict]:
    """Swedish players: SSF's API (official, monthly lists). Everyone else, or when SSF
    can't be reached: the FIDE rating website."""
    try:
        return await ssf.get_rating_history(fide_id)
    except (AccountNotFound, PlatformUnavailable) as exc:
        log.info("SSF has no ratings for FIDE ID %s (%s); asking FIDE", fide_id, exc)
    return await fide.get_rating_history(fide_id)


FETCHERS = {
    "lichess": lambda name: lichess.get_rating_history(name),
    "chesscom": lambda name: chesscom.get_rating_history(name),
    "fide": lambda fide_id: fide_history(fide_id),
}


def _problem(label: str, name: str, exc: BaseException) -> str:
    if isinstance(exc, AccountNotFound):
        return f"{label} has no account called {name}. Check the name on My account."
    if isinstance(exc, fide.FidePlayerNotFound):
        return f"No ELO rating history was found for the ID {name}. Check the FIDE/SSF ID on My account."
    return f"{label} couldn't be reached, so those ratings aren't shown. Try again later."


async def rating_history(user) -> RatingHistory:
    accounts = linked_accounts(user)
    results = await asyncio.gather(
        *(FETCHERS[key](name) for key, _label, name in accounts), return_exceptions=True
    )
    history = RatingHistory()
    for (key, label, name), result in zip(accounts, results, strict=True):
        if isinstance(result, BaseException):
            if not isinstance(result, (AccountNotFound, PlatformUnavailable, fide.FideError)):
                log.exception("Rating history from %s failed", key, exc_info=result)
            else:
                log.warning("Rating history from %s for %s failed: %s", key, name, result)
            history.problems.append(_problem(label, name, result))
        elif isinstance(result, History):
            history.series.extend(result.series)
            if result.note:
                history.problems.append(result.note)
            if result.source and result.series:
                history.sources.append(result.source)
        else:
            history.series.extend(result)
    return history
