"""Slows down password guessing: too many failed logins lock the login for a while.

Failures are counted over the last WINDOW seconds, three ways:
  - one account from one address: a person mistyping, or someone guessing one password
  - one account from anywhere: guessing spread over many addresses
  - one address, any account: one machine trying many accounts. The limit is generous,
    because a whole club or school can share one internet address

The counts live in memory (the app runs as one process); a restart clears them.
"""

import math
import time
from collections import deque
from dataclasses import dataclass
from threading import Lock

WINDOW = 15 * 60

LIMITS = {
    "pair": 5,       # account + address
    "account": 20,   # account, any address
    "address": 50,   # address, any account
}
MAX_KEYS = 20_000  # memory bound: the oldest counts are dropped beyond this


@dataclass(frozen=True)
class Blocked:
    retry_after: int  # seconds

    @property
    def minutes(self) -> int:
        return max(1, math.ceil(self.retry_after / 60))


class LoginLimiter:
    def __init__(
        self, limits: dict[str, int] = LIMITS, window: int = WINDOW, clock=time.monotonic
    ):
        self.limits = limits
        self.window = window
        self.clock = clock
        self._failures: dict[tuple[str, str], deque[float]] = {}
        self._lock = Lock()

    def _keys(self, account: str, address: str) -> list[tuple[str, str]]:
        return [
            ("pair", f"{account}\n{address}"),
            ("account", account),
            ("address", address),
        ]

    def _recent(self, key: tuple[str, str], now: float) -> deque[float] | None:
        times = self._failures.get(key)
        if times is None:
            return None
        while times and times[0] <= now - self.window:
            times.popleft()
        if not times:
            del self._failures[key]
            return None
        return times

    def check(self, account: str, address: str) -> Blocked | None:
        """Blocked if any count is at its limit; says when the next try is allowed."""
        now = self.clock()
        wait = 0.0
        with self._lock:
            for key in self._keys(account, address):
                times = self._recent(key, now)
                limit = self.limits[key[0]]
                if times is not None and len(times) >= limit:
                    # Free again once enough of the failures are older than the window
                    wait = max(wait, times[len(times) - limit] + self.window - now)
        return Blocked(math.ceil(wait)) if wait > 0 else None

    def failed(self, account: str, address: str) -> None:
        now = self.clock()
        with self._lock:
            if len(self._failures) >= MAX_KEYS:
                self._prune(now)
            for key in self._keys(account, address):
                times = self._failures.setdefault(key, deque())
                times.append(now)
                # Keep no more than the limit needs
                while len(times) > self.limits[key[0]]:
                    times.popleft()

    def succeeded(self, account: str, address: str) -> None:
        """The right password: this person's own mistakes are forgotten.

        The address count stays, so one success doesn't reset guessing at other accounts.
        """
        with self._lock:
            for key in self._keys(account, address)[:2]:
                self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()

    def _prune(self, now: float) -> None:
        for key in list(self._failures):
            self._recent(key, now)
        # Still full (a flood of different names): drop the oldest half
        if len(self._failures) >= MAX_KEYS:
            oldest = sorted(self._failures, key=lambda k: self._failures[k][-1])
            for key in oldest[: len(oldest) // 2]:
                del self._failures[key]


limiter = LoginLimiter()
