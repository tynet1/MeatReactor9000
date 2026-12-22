from datetime import datetime, timezone

import pytest

from meatreactor9000 import Freshness, FreshnessTracker, Observation


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def check(clock):
    tracker = FreshnessTracker(stale_after=10, clock=clock)

    def check(stamp, at=0.0, speed=1.0, version="V1", difficulty=1):
        clock.now = at
        values = {"TIME_STAMP": stamp, "GAME_SIM_SPEED": speed, "GAME_DIFFICULTY": difficulty}
        return tracker.check(Observation(datetime.now(timezone.utc), version, values, {}, {}))

    return check


def test_fresh_only_after_the_clock_moves(check):
    assert check("100", 0) is Freshness.UNCONFIRMED
    assert check("100", 1) is Freshness.UNCONFIRMED
    assert check("101", 2) is Freshness.FRESH


def test_stale_when_the_clock_stops(check):
    check("100", 0)
    check("101", 1)
    assert check("101", 11) is Freshness.FRESH
    assert check("101", 12) is Freshness.STALE
    assert check("102", 13) is Freshness.FRESH


def test_paused(check):
    check("100", 0)
    check("101", 1)
    assert check("101", 2, speed=0.0) is Freshness.PAUSED


def test_time_spent_paused_does_not_count_as_stale(check):
    check("100", 0)
    check("101", 1)
    assert check("101", 60, speed=0.0) is Freshness.PAUSED
    assert check("101", 65) is Freshness.FRESH
    assert check("101", 71) is Freshness.STALE


def test_default_limit_allows_for_the_real_clock_rate(clock):
    tracker = FreshnessTracker(clock=clock)

    def check(stamp):
        values = {"TIME_STAMP": stamp, "GAME_SIM_SPEED": 1.0}
        return tracker.check(Observation(datetime.now(timezone.utc), "V1", values, {}, {}))

    check("549")
    clock.now = 10
    assert check("550") is Freshness.FRESH
    clock.now = 20.3
    assert check("550") is Freshness.FRESH


def test_loading_a_save_starts_a_new_run(check):
    check("100", 0)
    check("101", 1)
    assert check("50", 2) is Freshness.NEW_RUN
    assert check("50", 3) is Freshness.UNCONFIRMED
    assert check("51", 4) is Freshness.FRESH


def test_version_change_starts_a_new_run(check):
    check("100", 0)
    assert check("101", 1, version="V2") is Freshness.NEW_RUN


def test_difficulty_change_starts_a_new_run(check):
    check("100", 0)
    assert check("101", 1, difficulty=None) is Freshness.FRESH
    assert check("102", 2, difficulty=2) is Freshness.NEW_RUN


@pytest.mark.parametrize("stamp", [None, "yesterday", "nan"])
def test_unreadable_clock_is_unknown(check, stamp):
    assert check(stamp) is Freshness.UNKNOWN


def test_only_fresh_is_usable():
    assert [state for state in Freshness if state.usable] == [Freshness.FRESH]
