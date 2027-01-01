"""The only place product code reads time. Callers inject a clock, so tests can control it."""

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol


class UtcClock(Protocol):
    """Calendar time, for ledger entries and for the UTC day and month of a limit."""

    def now(self) -> datetime:
        """The current time as a timezone-aware UTC datetime. It can move backward."""


class MonotonicClock(Protocol):
    """Elapsed time, for the run time limit and timeouts."""

    def seconds(self) -> float:
        """Seconds from an arbitrary start, so only differences mean anything."""


class SystemUtcClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class SystemMonotonicClock:
    def seconds(self) -> float:
        return time.monotonic()


def utc_text(now: datetime) -> str:
    """The one text format for times, which sorts in time order."""
    if now.utcoffset() != timedelta(0):
        raise ValueError("the clock must give timezone-aware UTC times")
    return now.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"
