"""Every reason a call is rejected, before anything is sent or reserved."""

from collections.abc import Callable
from pathlib import Path

import pytest

from freelunch.budget import Answered, CallRequest, Failed, Gateway, Reason, Rejected, limits
from freelunch.ledger import (
    Kind,
    Mark,
    create_ledger,
    ledger_path,
    open_ledger,
    unrecorded_path,
)
from freelunch.llm import FakeModel, ModelTimeoutError
from tests.budget.conftest import LARGEST, REQUEST, RESERVED, assert_rejected, open_for_calls
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import entries
from tests.worker import CONTEXT, exit_code, start_worker

ONE_OVER = CallRequest(LARGEST.models, "x", LARGEST.max_output_tokens)


class RealModel(FakeModel):
    """Stands in for a real provider without calling one."""

    real_provider = True


def _write(path: Path, clock: ControlledClock, kind: Kind) -> None:
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        {Kind.STOP: writer.stop, Kind.BLOCK: writer.block}[kind]("checking")


def test_the_limits_are_those_of_the_experiment_rules() -> None:
    assert limits.MONTH_MICRO_USD == 10_000_000
    assert limits.DAY_MICRO_USD == 500_000
    assert limits.CALL_MICRO_USD == 100_000
    assert limits.CALL_TIMEOUT_SECONDS == 120


@pytest.mark.parametrize(
    ("request_", "reason"),
    [
        (CallRequest(("fake/small",), "", 0), Reason.INVALID_REQUEST),
        (CallRequest(("fake/small",), "", -1), Reason.INVALID_REQUEST),
        (CallRequest(("fake/small",), "", True), Reason.INVALID_REQUEST),
        (CallRequest(("fake/small",), "\ud800", 1), Reason.INVALID_REQUEST),
        (CallRequest((), "", 1), Reason.INVALID_REQUEST),
        (CallRequest(("other/model",), "", 1), Reason.UNAPPROVED_MODEL),
        (CallRequest(("fake/small", "other/model"), "", 1), Reason.UNAPPROVED_MODEL),
        (ONE_OVER, Reason.CALL_LIMIT),
        (CallRequest(("fake/small",), "", 10**5000), Reason.CALL_LIMIT),
    ],
    ids=[
        "no-output",
        "negative-output",
        "boolean-output",
        "invalid-text",
        "no-model",
        "unapproved",
        "unapproved-fallback",
        "over-the-call-limit",
        "enormous-output",
    ],
)
def test_a_request_that_may_never_run_is_rejected(
    path: Path,
    clock: ControlledClock,
    model: FakeModel,
    gateway: Gateway,
    request_: CallRequest,
    reason: Reason,
) -> None:
    before = entries(path, clock)
    assert_rejected(gateway, reason, request_)
    assert model.requests == []
    assert entries(path, clock) == before


def test_a_call_exactly_at_every_limit_is_allowed(
    new_path: Path, clock: ControlledClock, model: FakeModel
) -> None:
    open_for_calls(new_path, clock, month=9_900_000, day=400_000)
    assert isinstance(Gateway(new_path, clock, model).call(LARGEST), Answered)


@pytest.mark.parametrize(
    ("month", "day", "reason"),
    [
        (9_900_001, 0, Reason.MONTH_LIMIT),
        (400_001, 400_001, Reason.DAY_LIMIT),
        (9_900_001, 400_001, Reason.MONTH_LIMIT),
    ],
)
def test_one_micro_usd_over_a_limit_is_rejected(
    new_path: Path,
    clock: ControlledClock,
    model: FakeModel,
    month: int,
    day: int,
    reason: Reason,
) -> None:
    open_for_calls(new_path, clock, month, day)
    assert_rejected(Gateway(new_path, clock, model), reason, LARGEST)
    assert model.requests == []


@pytest.mark.parametrize(
    ("month", "day", "reason"),
    [
        (10_000_000 - 104, 0, Reason.MONTH_LIMIT),
        (500_000 - 104, 500_000 - 104, Reason.DAY_LIMIT),
        (10_000_000 - 105, 500_000 - 105, Reason.CALL_LIMIT),
    ],
)
def test_a_call_limit_is_given_only_while_a_cheaper_call_would_fit(
    new_path: Path, clock: ControlledClock, model: FakeModel, month: int, day: int, reason: Reason
) -> None:
    open_for_calls(new_path, clock, month, day)
    assert_rejected(Gateway(new_path, clock, model), reason, ONE_OVER)


def test_the_limits_start_again_with_the_next_day_and_month(
    new_path: Path, clock: ControlledClock, gateway: Gateway
) -> None:
    open_for_calls(new_path, clock, month=9_900_001, day=400_001)
    clock.set("2026-12-31T23:59:59.999999Z")
    assert_rejected(gateway, Reason.MONTH_LIMIT, LARGEST)
    clock.set("2027-01-01T00:00:00Z")
    assert isinstance(gateway.call(LARGEST), Answered)


@pytest.mark.parametrize(
    ("kind", "reason"), [(Kind.STOP, Reason.STOPPED), (Kind.BLOCK, Reason.BLOCKED)]
)
def test_a_stop_or_block_rejects_every_call_and_says_why(
    path: Path, clock: ControlledClock, gateway: Gateway, kind: Kind, reason: Reason
) -> None:
    _write(path, clock, kind)
    # A request over its own limit must not hide the reason that ends the run.
    for request_ in (REQUEST, ONE_OVER):
        assert gateway.call(request_) == Rejected(reason, f"since {START}: checking")


def test_an_unrecorded_cost_rejects_every_call(
    path: Path, model: FakeModel, gateway: Gateway
) -> None:
    unrecorded_path(path).touch()
    assert_rejected(gateway, Reason.UNRECORDED_COST, ONE_OVER)
    assert model.requests == []


def _missing(path: Path) -> None:
    path.unlink()


def _damaged(path: Path) -> None:
    path.write_bytes(b"not a ledger")


@pytest.mark.parametrize("break_", [_missing, _damaged])
def test_an_unreadable_ledger_rejects_the_call(
    path: Path, model: FakeModel, gateway: Gateway, break_: Callable[[Path], None]
) -> None:
    assert isinstance(gateway.call(REQUEST), Answered)
    break_(path)
    assert_rejected(gateway, Reason.UNREADABLE_LEDGER)
    assert len(model.requests) == 1


def test_a_model_needs_a_ledger_with_its_mark(path: Path, clock: ControlledClock) -> None:
    live = ledger_path("live")
    create_ledger(live, clock, Mark.LIVE)
    open_for_calls(live, clock)
    for ledger, model in ((path, RealModel()), (live, FakeModel())):
        assert_rejected(Gateway(ledger, clock, model), Reason.MARK_MISMATCH)
        assert model.requests == []


def test_a_clock_behind_the_ledger_rejects_the_call(
    path: Path, clock: ControlledClock, model: FakeModel, gateway: Gateway
) -> None:
    clock.advance(seconds=-1)
    for request_ in (REQUEST, ONE_OVER):
        assert_rejected(gateway, Reason.CLOCK_BEHIND, request_)
    assert model.requests == []


def test_a_second_caller_cannot_reserve_while_another_is_writing(
    path: Path, clock: ControlledClock, model: FakeModel
) -> None:
    with open_ledger(path, clock) as ledger, ledger.write():
        assert_rejected(Gateway(path, clock, model, busy_seconds=0), Reason.LEDGER_BUSY)
    assert model.requests == []


def test_a_reservation_that_cannot_be_written_rejects_the_call(
    path: Path, clock: ControlledClock, model: FakeModel, gateway: Gateway
) -> None:
    # SQLite keeps its rollback journal here, so it cannot begin to write.
    path.with_name(f"{path.name}-journal").mkdir()
    assert_rejected(gateway, Reason.LEDGER_WRITE_FAILED)
    assert model.requests == []


def _call_at_the_barrier(path: str, barrier: object) -> None:
    # A timeout costs the whole reservation, so a finished call frees nothing for the others.
    gateway = Gateway(
        Path(path), ControlledClock(), FakeModel([ModelTimeoutError("too slow")]), busy_seconds=30
    )
    barrier.wait(30)  # type: ignore[attr-defined]
    outcome = gateway.call(LARGEST)
    if not isinstance(outcome, Failed):
        assert isinstance(outcome, Rejected)
        assert outcome.reason is Reason.DAY_LIMIT


def test_concurrent_calls_cannot_exceed_a_limit(new_path: Path, clock: ControlledClock) -> None:
    open_for_calls(new_path, clock, month=300_000, day=300_000)
    barrier = CONTEXT.Barrier(4)
    workers = [
        start_worker(_call_at_the_barrier, str(new_path.resolve()), barrier) for _ in range(4)
    ]
    assert [exit_code(worker, 60) for worker in workers] == [0] * 4
    kinds = [entry.kind for entry in entries(new_path, clock)]
    assert kinds.count(Kind.RESERVATION) == kinds.count(Kind.SETTLEMENT) == 2


def test_an_earlier_call_uses_up_the_limits(new_path: Path, clock: ControlledClock) -> None:
    open_for_calls(new_path, clock, month=500_000 - RESERVED, day=500_000 - RESERVED)
    gateway = Gateway(new_path, clock, FakeModel([ModelTimeoutError("too slow")]))
    assert isinstance(gateway.call(REQUEST), Failed)
    assert_rejected(gateway, Reason.DAY_LIMIT, CallRequest(("fake/small",), "", 1))
