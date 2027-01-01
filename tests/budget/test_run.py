"""The step and time limits of a run, and the allowance each step begins with."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from freelunch.budget import (
    Allowance,
    Answered,
    CallRequest,
    Gateway,
    Reason,
    Rejected,
    Run,
)
from freelunch.ledger import Kind, unrecorded_path
from freelunch.llm import FakeModel, ModelTimeoutError
from tests.budget.conftest import (
    LARGEST,
    REQUEST,
    RESERVED,
    ActingModel,
    add_control,
    open_for_calls,
    reason_of,
)
from tests.conftest import ControlledClock
from tests.ledger.conftest import entries, raw

CHEAPEST = CallRequest(("fake/small",), "", 1)  # 105 micro-USD.
OVER_THE_CALL_LIMIT = CallRequest(("fake/small",), "x", LARGEST.max_output_tokens)
INVALID = CallRequest((), "", 0)


class Stopwatch:
    """Elapsed time that moves only when a test moves it, from a start other than zero."""

    def __init__(self) -> None:
        self.time = 5000.0

    def seconds(self) -> float:
        return self.time


@pytest.fixture
def stopwatch() -> Stopwatch:
    return Stopwatch()


@pytest.fixture
def run(gateway: Gateway, stopwatch: Stopwatch) -> Run:
    return Run(gateway, stopwatch)


def test_a_run_has_twenty_steps_with_or_without_calls(run: Run, model: FakeModel) -> None:
    for step in range(20):
        assert isinstance(run.begin_step(), Allowance)
        if step % 2:
            assert isinstance(run.call(REQUEST), Answered)
    for _ in range(2):
        assert reason_of(run.begin_step()) is Reason.STEP_LIMIT
        assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT
    assert len(model.requests) == 10


def test_a_new_run_counts_from_zero(run: Run, gateway: Gateway, stopwatch: Stopwatch) -> None:
    for _ in range(20):
        run.begin_step()
    stopwatch.time += 1800
    assert reason_of(run.begin_step()) is Reason.STEP_LIMIT
    again = Run(gateway, stopwatch)
    assert isinstance(again.begin_step(), Allowance)
    assert isinstance(again.call(REQUEST), Answered)


def test_a_call_needs_a_step(run: Run, model: FakeModel) -> None:
    assert reason_of(run.call(INVALID)) is Reason.STEP_LIMIT
    assert model.requests == []


@pytest.mark.parametrize(
    ("first", "reason"),
    [
        (REQUEST, None),
        (OVER_THE_CALL_LIMIT, Reason.CALL_LIMIT),
        (INVALID, Reason.INVALID_REQUEST),
    ],
    ids=["answered", "over-the-limit", "invalid"],
)
def test_a_step_allows_one_call_even_if_it_is_rejected(
    run: Run, model: FakeModel, first: CallRequest, reason: Reason | None
) -> None:
    run.begin_step()
    outcome = run.call(first)
    assert (reason_of(outcome) if isinstance(outcome, Rejected) else None) is reason
    sent = len(model.requests)
    assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT
    assert len(model.requests) == sent
    assert isinstance(run.begin_step(), Allowance)
    assert isinstance(run.call(REQUEST), Answered)


def test_a_step_that_makes_no_call_leaves_none_for_the_next(run: Run) -> None:
    run.begin_step()
    run.begin_step()
    assert isinstance(run.call(REQUEST), Answered)
    assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT


def test_steps_end_when_the_time_is_used(run: Run, stopwatch: Stopwatch) -> None:
    stopwatch.time += 1799.5
    assert isinstance(run.begin_step(), Allowance)
    stopwatch.time += 0.5
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT


def test_a_refused_step_allows_no_call(
    run: Run, path: Path, clock: ControlledClock, stopwatch: Stopwatch, model: FakeModel
) -> None:
    run.begin_step()
    unrecorded_path(path).touch()
    assert reason_of(run.begin_step()) is Reason.UNRECORDED_COST
    unrecorded_path(path).unlink()
    assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT
    run.begin_step()
    stopwatch.time += 1800
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT
    assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT
    assert model.requests == []


def test_a_call_must_fit_in_the_time_with_its_full_timeout(
    run: Run, model: FakeModel, stopwatch: Stopwatch
) -> None:
    stopwatch.time += 1680
    run.begin_step()
    assert isinstance(run.call(REQUEST), Answered)
    run.begin_step()
    stopwatch.time += 0.5
    # The time limit ends the run, so an invalid request must not hide it.
    assert run.call(INVALID) == Rejected(
        Reason.TIME_LIMIT, "a call can take 120 seconds, and 119 are left"
    )
    run.begin_step()
    stopwatch.time += 200
    assert run.call(REQUEST) == Rejected(
        Reason.TIME_LIMIT, "a call can take 120 seconds, and 0 are left"
    )
    assert len(model.requests) == 1


class WaitingClock(ControlledClock):
    """Lets run time pass whenever a transaction starts, as waiting for the ledger does."""

    def __init__(self, stopwatch: Stopwatch) -> None:
        super().__init__()
        self._stopwatch = stopwatch
        self.wait = 0.0

    def now(self) -> datetime:
        self._stopwatch.time += self.wait
        return super().now()


def test_waiting_for_the_ledger_counts_as_run_time(
    path: Path, clock: ControlledClock, stopwatch: Stopwatch, model: FakeModel
) -> None:
    waiting = WaitingClock(stopwatch)
    run = Run(Gateway(path, waiting, model), stopwatch)
    before = entries(path, clock)
    stopwatch.time += 1679
    run.begin_step()
    waiting.wait = 2
    # The time limit is documented before the ledger's own reasons.
    waiting.advance(seconds=-1)
    assert reason_of(run.call(REQUEST)) is Reason.TIME_LIMIT
    stopwatch.time = 5000.0 + 1799
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT
    waiting.advance(seconds=1)
    stopwatch.time = 5000.0 + 1799
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT
    assert reason_of(run.call(REQUEST)) is Reason.STEP_LIMIT
    assert model.requests == []
    assert entries(path, clock) == before


def test_a_ledger_that_stays_locked_is_busy_even_if_the_time_ran_out_meanwhile(
    path: Path, clock: ControlledClock, stopwatch: Stopwatch, model: FakeModel
) -> None:
    class EndingStopwatch(Stopwatch):
        """Gives an earlier time once, then one after the end of the run."""

        early: float | None = None

        def seconds(self) -> float:
            if self.early is None:
                return self.time
            [early, self.early] = self.early, None
            return early

    ending = EndingStopwatch()
    run = Run(Gateway(path, clock, model, busy_seconds=0), ending)
    run.begin_step()
    ending.time += 1800
    with raw(path) as other:
        other.execute("BEGIN IMMEDIATE")
        ending.early = ending.time - 1000
        assert reason_of(run.call(REQUEST)) is Reason.LEDGER_BUSY
        ending.early = ending.time - 1000
        assert reason_of(run.begin_step()) is Reason.LEDGER_BUSY
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT
    assert model.requests == []


def test_only_elapsed_time_counts(run: Run, clock: ControlledClock) -> None:
    clock.advance(days=1)
    assert isinstance(run.begin_step(), Allowance)
    assert isinstance(run.call(REQUEST), Answered)


def test_a_step_gives_what_is_left_of_the_month_and_the_day(
    new_path: Path, clock: ControlledClock, stopwatch: Stopwatch
) -> None:
    open_for_calls(new_path, clock, month=3_000_000, day=100_000)
    run = Run(Gateway(new_path, clock, FakeModel([ModelTimeoutError("too slow")])), stopwatch)
    before = entries(new_path, clock)
    assert run.begin_step() == Allowance(7_000_000, 400_000)
    assert entries(new_path, clock) == before
    run.call(REQUEST)  # A timeout costs the whole reservation.
    assert run.begin_step() == Allowance(7_000_000 - RESERVED, 400_000 - RESERVED)
    clock.advance(days=1)
    assert run.begin_step() == Allowance(7_000_000 - RESERVED, 500_000)


def test_open_reservations_count_against_the_allowance(
    path: Path, clock: ControlledClock, stopwatch: Stopwatch
) -> None:
    seen: list[object] = []
    other = Gateway(path, clock, FakeModel())
    model = ActingModel(lambda: seen.append(other.allowance()))
    run = Run(Gateway(path, clock, model), stopwatch)
    run.begin_step()
    run.call(REQUEST)
    assert seen == [Allowance(10_000_000 - RESERVED, 500_000 - RESERVED)]


@pytest.mark.parametrize(
    ("month", "day", "expected"),
    [
        (10_000_000 - 105, 500_000 - 105, Allowance(105, 105)),
        (10_000_000 - 104, 0, Reason.MONTH_LIMIT),
        (500_000 - 104, 500_000 - 104, Reason.DAY_LIMIT),
    ],
)
def test_a_step_begins_only_if_the_cheapest_call_fits(
    new_path: Path,
    clock: ControlledClock,
    stopwatch: Stopwatch,
    month: int,
    day: int,
    expected: Allowance | Reason,
) -> None:
    open_for_calls(new_path, clock, month, day)
    run = Run(Gateway(new_path, clock, FakeModel()), stopwatch)
    outcome = run.begin_step()
    if isinstance(expected, Reason):
        assert reason_of(outcome) is expected
    else:
        assert outcome == expected
        assert isinstance(run.call(CHEAPEST), Answered)


def _stopped(path: Path, clock: ControlledClock) -> None:
    add_control(path, clock, Kind.STOP)


def _blocked(path: Path, clock: ControlledClock) -> None:
    add_control(path, clock, Kind.BLOCK)


def _behind(path: Path, clock: ControlledClock) -> None:
    clock.advance(seconds=-1)


def _missing(path: Path, clock: ControlledClock) -> None:
    path.unlink()


def _read_only(path: Path, clock: ControlledClock) -> None:
    path.chmod(0o444)


@pytest.mark.parametrize(
    ("break_", "reason"),
    [
        (_stopped, Reason.STOPPED),
        (_blocked, Reason.BLOCKED),
        (_behind, Reason.CLOCK_BEHIND),
        (_missing, Reason.UNREADABLE_LEDGER),
        (_read_only, Reason.LEDGER_WRITE_FAILED),
    ],
)
def test_whatever_rejects_every_call_refuses_the_step(
    path: Path,
    clock: ControlledClock,
    run: Run,
    break_: Callable[[Path, ControlledClock], None],
    reason: Reason,
) -> None:
    break_(path, clock)
    try:
        assert reason_of(run.begin_step()) is reason
    finally:
        if path.exists():
            path.chmod(0o644)  # Windows cannot delete a read-only file.


def test_a_run_reaches_its_limits_before_the_ledger_is_read(
    run: Run, path: Path, stopwatch: Stopwatch
) -> None:
    run.begin_step()
    path.unlink()
    stopwatch.time += 1800
    assert reason_of(run.call(REQUEST)) is Reason.TIME_LIMIT
    assert reason_of(run.begin_step()) is Reason.TIME_LIMIT
