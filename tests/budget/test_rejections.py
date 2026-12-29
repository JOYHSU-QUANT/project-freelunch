"""Every reason a call is rejected, before anything is sent or reserved."""

from collections.abc import Callable, Iterator
from datetime import datetime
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
from tests.budget.conftest import (
    LARGEST,
    REQUEST,
    RESERVED,
    ActingModel,
    assert_rejected,
    open_for_calls,
)
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import entries, raw
from tests.worker import CONTEXT, exit_code, start_worker

ONE_OVER = CallRequest(LARGEST.models, "x", LARGEST.max_output_tokens)


class ShortText(str):
    """Text that claims to hold no bytes, which would make it cheap."""

    def encode(self, encoding: str = "utf-8", errors: str = "strict") -> bytes:
        return b""


class Disguised(str):
    """A model name that passes for an approved one."""

    def __eq__(self, other: object) -> bool:
        return other == "fake/small"

    def __hash__(self) -> int:
        return hash("fake/small")


class ChangingModels(tuple[str, ...]):
    """An approved model when it is checked, and another one later."""

    def __new__(cls) -> "ChangingModels":
        return super().__new__(cls, ("other/model",))

    def __iter__(self) -> Iterator[str]:
        return iter(("fake/small",))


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
        (CallRequest(("fake/small",), "", 1.5), Reason.INVALID_REQUEST),  # type: ignore[arg-type]
        (CallRequest(("fake/small",), b"x", 1), Reason.INVALID_REQUEST),  # type: ignore[arg-type]
        (CallRequest(("fake/small",), ShortText("x"), 1), Reason.INVALID_REQUEST),
        (CallRequest((1,), "", 1), Reason.INVALID_REQUEST),  # type: ignore[arg-type]
        (CallRequest((Disguised("other/model"),), "", 1), Reason.INVALID_REQUEST),
        (CallRequest(ChangingModels(), "", 1), Reason.INVALID_REQUEST),
        (CallRequest(("other/model",), "", 1), Reason.UNAPPROVED_MODEL),
        (CallRequest(("fake/small", "other/model"), "", 1), Reason.UNAPPROVED_MODEL),
        (ONE_OVER, Reason.CALL_LIMIT),
        (CallRequest(("fake/small",), "", 10**1_000_010), Reason.CALL_LIMIT),
    ],
    ids=[
        "no-output",
        "negative-output",
        "boolean-output",
        "invalid-text",
        "no-model",
        "fractional-output",
        "bytes",
        "text-that-hides-its-length",
        "number-as-model",
        "disguised-model",
        "changing-models",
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


def test_each_value_of_a_request_is_read_only_once(
    path: Path, clock: ControlledClock, model: FakeModel, gateway: Gateway
) -> None:
    later = {"models": ("other/model",), "prompt": "x" * 1000, "max_output_tokens": 1000}
    seen = set()

    class ChangingRequest(CallRequest):
        def __getattribute__(self, name: str) -> object:
            if name in seen:
                return later[name]
            if name in later:
                seen.add(name)
            return super().__getattribute__(name)

    request = ChangingRequest(REQUEST.models, REQUEST.prompt, REQUEST.max_output_tokens)
    assert isinstance(gateway.call(request), Answered)
    [sent] = model.requests
    assert (sent.models, sent.prompt, sent.max_output_tokens) == (("fake/small",), "", 180)
    assert entries(path, clock)[-2].amount_micro_usd == RESERVED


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


def test_damage_after_opening_the_ledger_rejects_the_call(
    path: Path, clock: ControlledClock, model: FakeModel
) -> None:
    class DamagingClock(ControlledClock):
        """Damages the ledger when the transaction starts, once the opening checks have passed."""

        def now(self) -> datetime:
            with path.open("r+b") as file:
                file.seek(100 * 4096)
                file.write(bytes(300 * 4096))
            return super().now()

    # Larger than SQLite's cache, which would hide the damage.
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        for _ in range(4000):
            writer.block("x" * 1000)
        writer.lift("ready")
    assert_rejected(Gateway(path, DamagingClock(), model), Reason.UNREADABLE_LEDGER)
    assert model.requests == []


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
    path.chmod(0o444)
    try:
        # A request over its own limit must not hide the reason that ends the run.
        for request_ in (REQUEST, ONE_OVER):
            assert_rejected(gateway, Reason.LEDGER_WRITE_FAILED, request_)
    finally:
        path.chmod(0o644)  # Windows cannot delete a read-only file.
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


def test_a_lowered_correction_restores_no_allowance(new_path: Path, clock: ControlledClock) -> None:
    open_for_calls(new_path, clock, month=400_000, day=400_000)
    gateway = Gateway(new_path, clock, FakeModel([ModelTimeoutError("too slow")]))
    assert isinstance(gateway.call(LARGEST), Failed)
    with open_ledger(new_path, clock) as ledger, ledger.write() as writer:
        writer.correct(ledger.entries()[-1].id, 0)
    assert_rejected(gateway, Reason.DAY_LIMIT)


def test_the_check_and_the_reservation_share_one_transaction(path: Path) -> None:
    class CountingClock(ControlledClock):
        transactions = 0  # Each one reads the clock once.

        def now(self) -> datetime:
            self.transactions += 1
            return super().now()

    clock = CountingClock()
    before_sending = []
    model = ActingModel(lambda: before_sending.append(clock.transactions))
    assert isinstance(Gateway(path, clock, model).call(REQUEST), Answered)
    assert before_sending == [1]


def test_the_first_reason_in_the_documented_order_is_given(
    new_path: Path, clock: ControlledClock
) -> None:
    """Each step removes the cause just given and keeps every later one.

    Only the read-only file starts late, because a busy ledger needs a real write lock.
    """
    missing = new_path.with_name("missing.db")
    unapproved = CallRequest(("other/model",), "", 1)
    model = FakeModel()
    assert_rejected(
        Gateway(missing, clock, model),
        Reason.INVALID_REQUEST,
        CallRequest(("other/model",), "", 0),
    )
    assert_rejected(Gateway(missing, clock, model), Reason.UNAPPROVED_MODEL, unapproved)
    assert_rejected(Gateway(missing, clock, RealModel()), Reason.UNREADABLE_LEDGER, ONE_OVER)

    with open_ledger(new_path, clock) as ledger, ledger.write() as writer:
        writer.opening_spend(10_000_000, 500_000)
    unrecorded_path(new_path).touch()
    clock.advance(seconds=-1)
    gateway = Gateway(new_path, clock, model, busy_seconds=0)
    with raw(new_path) as other:
        other.execute("BEGIN IMMEDIATE")
        assert_rejected(Gateway(new_path, clock, RealModel()), Reason.MARK_MISMATCH, ONE_OVER)
        assert_rejected(gateway, Reason.LEDGER_BUSY, ONE_OVER)
    new_path.chmod(0o444)
    try:
        assert_rejected(gateway, Reason.CLOCK_BEHIND, ONE_OVER)
        clock.advance(seconds=1)
        assert_rejected(gateway, Reason.LEDGER_WRITE_FAILED, ONE_OVER)
    finally:
        new_path.chmod(0o644)
    assert_rejected(gateway, Reason.UNRECORDED_COST, ONE_OVER)
    unrecorded_path(new_path).unlink()
    assert_rejected(gateway, Reason.STOPPED, ONE_OVER)
    with open_ledger(new_path, clock) as ledger, ledger.write() as writer:
        writer.resume("ready")
    assert_rejected(gateway, Reason.BLOCKED, ONE_OVER)
    with open_ledger(new_path, clock) as ledger, ledger.write() as writer:
        writer.lift("ready")
    assert_rejected(gateway, Reason.MONTH_LIMIT, ONE_OVER)
    assert model.requests == []
