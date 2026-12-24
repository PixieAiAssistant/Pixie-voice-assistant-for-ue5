"""Which Live model to connect to while Google refuses one of them because its quota is used up.

Quotas are counted per model: when one is refused, the other one usually answers. The user is not told about the change,
Pixie just goes on; the chosen model comes back by itself at a later reconnect. Only when no model is left is there
something to tell. A free key may open about 20 connections a day to gemini-live-1 (24.12.2026); Google's day ends at
midnight in California.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Callable, Sequence

REST_SECONDS = 30 * 60.0        # a refused model is not asked again before this
HANDLE_SECONDS = 50 * 60.0      # how long a left session can be continued
RETRY_SECONDS = 60.0            # pause between tries when no model is left


class LiveModels:
    def __init__(self, models: Sequence[str], preferred: str, clock: Callable[[], float] = time.monotonic) -> None:
        self._models, self._clock = tuple(models), clock
        self.prefer(preferred)

    def prefer(self, model: str) -> None:
        """The model from the settings; everything known about refusals is forgotten."""
        self.preferred = model
        self._refused: dict[str, float] = {}
        self._left: dict[str, tuple[str, float]] = {}       # model -> (session handle, when it was left)

    def _order(self) -> list[str]:
        return [self.preferred] + [m for m in self._models if m != self.preferred]

    def _resting(self, model: str) -> bool:
        at = self._refused.get(model)
        return at is not None and self._clock() - at < REST_SECONDS

    def refused(self, model: str) -> tuple[str | None, str | None]:
        """`model` has no quota left: (the model to go on with, its session to continue if there is one)."""
        self._refused[model] = self._clock()
        self._left.pop(model, None)
        for other in self._order():
            if not self._resting(other):
                handle, at = self._left.pop(other, (None, 0.0))
                return other, handle if handle and self._clock() - at < HANDLE_SECONDS else None
        return None, None

    def longest_refused(self) -> str:
        """The one to try first when all are used up."""
        return min(self._order(), key=lambda m: self._refused.get(m, 0.0))

    def at_reconnect(self, model: str, handle: str | None) -> tuple[str, str | None]:
        """The session has to be renewed anyway: go back to the chosen model if it has had its rest. The session that is
        left is kept: if the chosen model still refuses, the conversation goes on there without a gap."""
        if model == self.preferred or self._resting(self.preferred):
            return model, handle
        if handle:
            self._left[model] = (handle, self._clock())
        return self.preferred, None


def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def daily_reset(now: dt.datetime | None = None) -> dt.datetime:
    """The next midnight in California (daily quotas start anew), in local time. Counted by hand: Windows has no time zone
    base for Python."""
    now = now or dt.datetime.now(dt.timezone.utc)
    utc = now.astimezone(dt.timezone.utc)
    start = dt.datetime.combine(_nth_sunday(utc.year, 3, 2), dt.time(10), dt.timezone.utc)      # 2:00 PST
    end = dt.datetime.combine(_nth_sunday(utc.year, 11, 1), dt.time(9), dt.timezone.utc)        # 2:00 PDT
    pacific = dt.timezone(dt.timedelta(hours=-7 if start <= utc < end else -8))
    midnight = dt.datetime.combine(utc.astimezone(pacific).date() + dt.timedelta(days=1), dt.time(0), pacific)
    return midnight.astimezone(now.tzinfo if now.tzinfo not in (None, dt.timezone.utc) else None)
