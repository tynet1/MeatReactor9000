"""Decide whether the game clock shows that observations are current.

The webserver can keep answering while the game is paused or stuck, so a
successful read is not proof of a current one.
"""

import time
from collections.abc import Callable
from enum import Enum

from .observation import Observation
from .variables import Value


# At normal speed the game clock moves one game minute about every 10 real
# seconds, so allow it to miss a couple of ticks before calling it stuck.
DEFAULT_STALE_AFTER = 30.0


class Freshness(Enum):
    FRESH = "fresh"
    """The game clock moved recently."""

    UNCONFIRMED = "unconfirmed"
    """No clock movement seen yet, so there is nothing to judge by."""

    PAUSED = "paused"
    """The game reports a simulation speed of 0."""

    STALE = "stale"
    """The clock has not moved for longer than the limit."""

    NEW_RUN = "new_run"
    """The clock went backwards, or the game version or difficulty changed. Start a new run."""

    UNKNOWN = "unknown"
    """The clock is missing or not a number."""

    @property
    def usable(self) -> bool:
        return self is Freshness.FRESH


class FreshnessTracker:
    """Feed it each observation in order; only act on `usable` results."""

    def __init__(
        self,
        stale_after: float = DEFAULT_STALE_AFTER,
        clock: Callable[[], float] = time.monotonic,
    ):
        if stale_after <= 0:
            raise ValueError("stale_after must be positive")
        self.stale_after = stale_after
        self._clock = clock
        self._version: str | None = None
        self._difficulty: Value = None
        self._stamp: float | None = None
        self._moved_at: float | None = None

    def check(self, observation: Observation) -> Freshness:
        now = self._clock()
        try:
            stamp = float(str(observation.values.get("TIME_STAMP")).replace(",", "."))
        except ValueError:
            return Freshness.UNKNOWN
        if stamp != stamp:  # NaN
            return Freshness.UNKNOWN

        previous = self._stamp
        same_run = self._same_run(observation)
        self._stamp, self._version = stamp, observation.game_version
        if previous is None:
            return Freshness.UNCONFIRMED
        if stamp < previous or not same_run:
            self._moved_at = None
            return Freshness.NEW_RUN
        if stamp > previous:
            self._moved_at = now

        if observation.values.get("GAME_SIM_SPEED") == 0:
            if self._moved_at is not None:
                # Time spent paused must not count towards going stale.
                self._moved_at = now
            return Freshness.PAUSED
        if self._moved_at is None:
            return Freshness.UNCONFIRMED
        if now - self._moved_at > self.stale_after:
            return Freshness.STALE
        return Freshness.FRESH

    def _same_run(self, observation: Observation) -> bool:
        """Compare version and difficulty with the last known ones, then remember them."""
        difficulty = observation.values.get("GAME_DIFFICULTY")
        previous = self._difficulty
        if difficulty is not None:
            self._difficulty = difficulty
        # A difficulty that could not be read says nothing about the run.
        changed = None not in (previous, difficulty) and previous != difficulty
        return observation.game_version == self._version and not changed
