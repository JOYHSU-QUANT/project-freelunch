"""The system clocks give the kind of time their interfaces promise."""

import time
from datetime import UTC, datetime

from freelunch.clock import MonotonicClock, SystemMonotonicClock, SystemUtcClock, UtcClock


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
