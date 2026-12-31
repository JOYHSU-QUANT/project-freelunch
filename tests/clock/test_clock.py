"""The system clocks give the kind of time their interfaces promise."""

import time
from datetime import UTC, datetime, timedelta, timezone

import pytest

from freelunch.clock import (
    MonotonicClock,
    SystemMonotonicClock,
    SystemUtcClock,
    UtcClock,
    utc_text,
)


def test_utc_clock_gives_the_current_time_in_utc() -> None:
    clock: UtcClock = SystemUtcClock()
    before = datetime.now(UTC)
    now = clock.now()
    after = datetime.now(UTC)
    assert now.tzinfo is UTC
    assert before <= now <= after


def test_monotonic_clock_reads_the_system_monotonic_clock() -> None:
    clock: MonotonicClock = SystemMonotonicClock()
    before = time.monotonic()
    seconds = clock.seconds()
    after = time.monotonic()
    assert before <= seconds <= after


def test_time_text_always_has_microseconds() -> None:
    assert utc_text(datetime(2026, 12, 31, 1, 2, 3, tzinfo=UTC)) == "2026-12-31T01:02:03.000000Z"


@pytest.mark.parametrize("zone", [None, timezone(timedelta(hours=8))])
def test_time_text_needs_a_utc_time(zone: timezone | None) -> None:
    with pytest.raises(ValueError, match="timezone-aware UTC"):
        utc_text(datetime(2026, 12, 31, tzinfo=zone))
