"""The system clocks give the kind of time their interfaces promise."""

from datetime import UTC, datetime

from freelunch.clock import MonotonicClock, SystemMonotonicClock, SystemUtcClock, UtcClock


def test_utc_clock_gives_the_current_time_in_utc() -> None:
    clock: UtcClock = SystemUtcClock()
    before = datetime.now(UTC)
    now = clock.now()
    after = datetime.now(UTC)
    assert now.tzinfo is UTC
    assert before <= now <= after


def test_monotonic_clock_never_moves_backward() -> None:
    clock: MonotonicClock = SystemMonotonicClock()
    readings = [clock.seconds() for _ in range(1000)]
    assert readings == sorted(readings)
