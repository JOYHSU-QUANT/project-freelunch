"""What a call that was sent costs, and what happens when its settlement fails."""

import json
import os
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from freelunch.budget import (
    Answered,
    CallRequest,
    Failed,
    Gateway,
    Reason,
    SettlementFailed,
    UnsavedCostError,
)
from freelunch.ledger import Kind, Spending, UnrecordedCost, open_ledger, unrecorded_path
from freelunch.llm import (
    FakeModel,
    ModelError,
    ModelRequest,
    ModelTimeoutError,
    NotSentError,
    Reply,
)
from tests.budget.conftest import REQUEST, RESERVED, ActingModel, assert_rejected
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import entries, raw
from tests.worker import CRASH, exit_code, start_worker

USD = Decimal("0.0002")
COST = 200


def _reply(cost_usd: object) -> Reply:
    return Reply("hello", "fake/small", 3, 4, cost_usd)


def test_an_answered_call_is_settled_at_its_reported_cost(
    path: Path, clock: ControlledClock
) -> None:
    model = FakeModel([Reply("hello", "fake/large", 3, 4, USD)])
    outcome = Gateway(path, clock, model).call(REQUEST)
    assert isinstance(outcome, Answered)
    assert outcome == Answered(outcome.call_id, COST, None, "hello", "fake/large", 3, 4)
    [reservation, settlement] = entries(path, clock)[-2:]
    assert (reservation.kind, reservation.amount_micro_usd) == (Kind.RESERVATION, RESERVED)
    assert (settlement.kind, settlement.amount_micro_usd) == (Kind.SETTLEMENT, COST)
    assert reservation.call_id == settlement.call_id == outcome.call_id
    assert settlement.reason is None


def test_the_request_holds_exactly_what_was_reserved_and_a_timeout(
    model: FakeModel, gateway: Gateway
) -> None:
    gateway.call(CallRequest(("fake/small", "fake/large"), "hi", 7))
    assert model.requests == [ModelRequest(("fake/small", "fake/large"), "hi", 7, 120)]


@pytest.mark.parametrize("models", [("fake/small", "fake/large"), ("fake/large", "fake/small")])
def test_a_call_reserves_the_price_of_the_most_expensive_model(
    path: Path, clock: ControlledClock, gateway: Gateway, models: tuple[str, ...]
) -> None:
    gateway.call(CallRequest(models, "", 1))
    assert entries(path, clock)[-2].amount_micro_usd == 1050
    assert_rejected(gateway, Reason.CALL_LIMIT, CallRequest(models, "", 19_980))


def test_the_ordinary_fake_reply_never_costs_more_than_its_reservation(
    path: Path, clock: ControlledClock, gateway: Gateway
) -> None:
    for request in (
        CallRequest(("fake/small",), "", 1),
        CallRequest(("fake/small",), "a b c d " * 100, 50),
    ):
        outcome = gateway.call(request)
        assert isinstance(outcome, Answered)
        assert outcome.note is None
    assert entries(path, clock)[-1].kind is Kind.SETTLEMENT


def test_the_reservation_is_saved_before_the_request_is_sent(
    path: Path, clock: ControlledClock
) -> None:
    seen = []
    model = ActingModel(lambda: seen.append(entries(path, clock)[-1]))
    Gateway(path, clock, model).call(REQUEST)
    [last] = seen
    assert last.kind is Kind.RESERVATION


def test_a_stop_during_a_call_lets_it_settle_and_prevents_the_next(
    path: Path, clock: ControlledClock
) -> None:
    def stop() -> None:
        with open_ledger(path, clock) as ledger, ledger.write() as writer:
            writer.stop("now")

    gateway = Gateway(path, clock, ActingModel(stop))
    assert isinstance(gateway.call(REQUEST), Answered)
    assert_rejected(gateway, Reason.STOPPED)


@pytest.mark.parametrize(
    "cost",
    [None, Decimal(-1), "0.0002", True, Decimal("NaN"), Decimal("Infinity"), Decimal(0)],
    ids=["missing", "negative", "text", "boolean", "nan", "infinite", "zero"],
)
def test_an_unusable_cost_settles_at_the_reservation_and_keeps_the_answer(
    path: Path, clock: ControlledClock, cost: object
) -> None:
    outcome = Gateway(path, clock, FakeModel([_reply(cost)])).call(REQUEST)
    assert isinstance(outcome, Answered)
    assert (outcome.text, outcome.cost_micro_usd) == ("hello", RESERVED)
    assert outcome.note == f"no usable cost: {cost!r}"
    settlement = entries(path, clock)[-1]
    assert (settlement.kind, settlement.amount_micro_usd) == (Kind.SETTLEMENT, RESERVED)
    assert settlement.reason == outcome.note


class Unshowable:
    def __repr__(self) -> str:
        raise RuntimeError("no text")


def test_an_error_whose_cost_cannot_be_read_still_settles(
    path: Path, clock: ControlledClock
) -> None:
    class UnreadableCostError(Exception):
        @property
        def cost_usd(self) -> Decimal:
            raise RuntimeError("no cost")

    outcome = Gateway(path, clock, FakeModel([UnreadableCostError()])).call(REQUEST)
    assert isinstance(outcome, Failed)
    assert outcome.note == "no usable cost after UnreadableCostError: a value that cannot be shown"
    assert entries(path, clock)[-1].amount_micro_usd == RESERVED


@pytest.mark.parametrize("cost", [-(10**5000), Unshowable()], ids=["long-number", "broken-value"])
def test_a_reported_cost_that_cannot_be_shown_still_settles(
    path: Path, clock: ControlledClock, cost: object
) -> None:
    outcome = Gateway(path, clock, FakeModel([_reply(cost)])).call(REQUEST)
    assert isinstance(outcome, Answered)
    assert outcome.note == "no usable cost: a value that cannot be shown"
    assert entries(path, clock)[-1].amount_micro_usd == RESERVED


@pytest.mark.parametrize(
    ("error", "cost", "reason"),
    [
        (NotSentError("refused"), 0, "the request was never sent"),
        (ModelTimeoutError("slow"), RESERVED, "no usable cost after ModelTimeoutError: None"),
        (ModelError("error 500"), RESERVED, "no usable cost after ModelError: None"),
        (ModelError("charged", USD), COST, None),
        (ModelError("free", Decimal(0)), RESERVED, "no usable cost after ModelError: Decimal('0')"),
        (
            ConnectionResetError("dropped"),
            RESERVED,
            "no usable cost after ConnectionResetError: None",
        ),
    ],
    ids=["not-sent", "timeout", "error", "error-with-cost", "error-with-zero", "unexpected"],
)
def test_a_call_without_an_answer_settles_as_the_error_rules_require(
    path: Path, clock: ControlledClock, error: Exception, cost: int, reason: str | None
) -> None:
    outcome = Gateway(path, clock, FakeModel([error])).call(REQUEST)
    assert isinstance(outcome, Failed)
    assert outcome == Failed(outcome.call_id, cost, reason, f"{type(error).__name__}: {error}")
    settlement = entries(path, clock)[-1]
    assert (settlement.kind, settlement.amount_micro_usd) == (Kind.SETTLEMENT, cost)
    assert settlement.reason == reason


@pytest.mark.parametrize("outcome", [_reply(Decimal("0.002")), ModelError("x", Decimal("0.002"))])
def test_a_cost_above_the_reservation_is_recorded_in_full_and_blocks(
    path: Path, clock: ControlledClock, outcome: Reply | Exception
) -> None:
    gateway = Gateway(path, clock, FakeModel([outcome]))
    result = gateway.call(REQUEST)
    assert isinstance(result, Answered | Failed)
    assert result.cost_micro_usd == 2000
    [settlement, block] = entries(path, clock)[-2:]
    assert (settlement.kind, settlement.amount_micro_usd) == (Kind.SETTLEMENT, 2000)
    assert (block.kind, block.call_id) == (Kind.BLOCK, result.call_id)
    assert (block.reserved_micro_usd, block.amount_micro_usd) == (RESERVED, 2000)
    assert_rejected(gateway, Reason.BLOCKED)


def test_an_error_that_cannot_be_shown_still_settles_and_blocks(
    path: Path, clock: ControlledClock
) -> None:
    class UnprintableError(ModelError):
        def __str__(self) -> str:
            raise RuntimeError("no message")

    gateway = Gateway(path, clock, FakeModel([UnprintableError("x", Decimal("0.002"))]))
    outcome = gateway.call(REQUEST)
    assert isinstance(outcome, Failed)
    assert (outcome.cost_micro_usd, outcome.detail) == (2000, "UnprintableError")
    assert_rejected(gateway, Reason.BLOCKED)


def test_a_reply_of_the_wrong_type_is_a_failed_call(path: Path, clock: ControlledClock) -> None:
    class BrokenModel(FakeModel):
        def send(self, request: ModelRequest) -> Reply:
            return None  # type: ignore[return-value]

    outcome = Gateway(path, clock, BrokenModel()).call(REQUEST)
    assert isinstance(outcome, Failed)
    assert outcome.detail == "TypeError: the client returned NoneType, not a reply"
    settlement = entries(path, clock)[-1]
    assert (settlement.kind, settlement.amount_micro_usd) == (Kind.SETTLEMENT, RESERVED)


def test_a_call_counts_in_the_day_and_month_of_its_reservation(
    path: Path, clock: ControlledClock
) -> None:
    clock.set("2026-12-31T23:59:59Z")
    model = ActingModel(lambda: clock.set("2027-01-01T00:00:01Z"), [_reply(USD)])
    assert isinstance(Gateway(path, clock, model).call(REQUEST), Answered)
    with open_ledger(path, clock) as ledger:
        settlement = ledger.entries()[-1]
        assert settlement.written_at.startswith("2027-01-01")
        assert ledger.months(settlement.id) == {"2026-12": COST}
        assert ledger.counted_for_limits("2026-12-31") == Spending(COST, COST)
        assert ledger.counted_for_limits("2027-01-01") == Spending(0, 0)


def _crash_during_a_call(path: str) -> None:
    model = ActingModel(lambda: os._exit(CRASH))
    Gateway(Path(path), ControlledClock(), model).call(REQUEST)


def test_a_crash_during_a_call_leaves_its_reservation_counting(
    path: Path, clock: ControlledClock
) -> None:
    assert exit_code(start_worker(_crash_during_a_call, str(path.resolve()))) == CRASH
    assert entries(path, clock)[-1].kind is Kind.RESERVATION
    with open_ledger(path, clock) as ledger:
        assert ledger.counted_for_limits(START[:10]) == Spending(RESERVED, RESERVED)


def test_an_interrupt_during_a_call_leaves_its_reservation_counting(
    path: Path, clock: ControlledClock
) -> None:
    def interrupt() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        Gateway(path, clock, ActingModel(interrupt)).call(REQUEST)
    assert entries(path, clock)[-1].kind is Kind.RESERVATION


@pytest.fixture
def failing(path: Path, clock: ControlledClock) -> Iterator[Gateway]:
    """A gateway whose first call cannot settle, because another writer takes the ledger."""
    with raw(path) as other:
        model = ActingModel(lambda: other.execute("BEGIN IMMEDIATE"), [_reply(Decimal("0.002"))])
        yield Gateway(path, clock, model, busy_seconds=0)


def test_a_failed_settlement_saves_the_cost_and_rejects_every_further_call(
    path: Path, clock: ControlledClock, failing: Gateway
) -> None:
    outcome = failing.call(REQUEST)
    assert isinstance(outcome, SettlementFailed)
    assert isinstance(outcome.call, Answered)
    assert (outcome.call.text, outcome.call.cost_micro_usd) == ("hello", 2000)
    assert outcome.detail == "LedgerBusyError: another connection is using the ledger"
    [line] = unrecorded_path(path).read_text(encoding="utf-8").splitlines()
    assert json.loads(line.partition(" ")[2]) == {
        "call_id": outcome.call.call_id,
        "cost_micro_usd": 2000,
        "reserved_at": START,
        "reason": None,
    }


def test_an_unrecorded_cost_keeps_why_it_is_not_the_reported_one(
    path: Path, clock: ControlledClock
) -> None:
    clock.advance(seconds=1)
    model = ActingModel(lambda: clock.advance(seconds=-1), [NotSentError("refused")])
    assert isinstance(Gateway(path, clock, model).call(REQUEST), SettlementFailed)
    assert '"cost_micro_usd": 0' in unrecorded_path(path).read_text(encoding="utf-8")
    assert '"reason": "the request was never sent"' in unrecorded_path(path).read_text(
        encoding="utf-8"
    )


def test_after_a_failed_settlement_every_gateway_rejects_calls(
    path: Path, clock: ControlledClock
) -> None:
    clock.advance(seconds=1)
    model = ActingModel(lambda: clock.advance(seconds=-1))
    gateway = Gateway(path, clock, model)
    assert isinstance(gateway.call(REQUEST), SettlementFailed)
    clock.advance(seconds=2)
    assert_rejected(Gateway(path, clock, FakeModel()), Reason.UNRECORDED_COST)
    unrecorded_path(path).unlink()  # The gateway that failed remembers it even so.
    assert_rejected(gateway, Reason.UNRECORDED_COST)
    assert len(model.requests) == 1


def test_a_cost_too_large_for_the_ledger_is_saved_as_unrecorded(
    path: Path, clock: ControlledClock
) -> None:
    outcome = Gateway(path, clock, FakeModel([_reply(Decimal("1e999999"))])).call(REQUEST)
    assert isinstance(outcome, SettlementFailed)
    assert unrecorded_path(path).exists()


def test_an_interrupt_during_settlement_saves_the_cost_and_still_interrupts(
    path: Path, clock: ControlledClock
) -> None:
    class InterruptingClock(ControlledClock):
        def now(self) -> datetime:
            if model.requests:
                raise KeyboardInterrupt
            return super().now()

    model = FakeModel([_reply(USD)])
    with pytest.raises(KeyboardInterrupt):
        Gateway(path, InterruptingClock(), model).call(REQUEST)
    assert '"cost_micro_usd": 200' in unrecorded_path(path).read_text(encoding="utf-8")
    assert entries(path, clock)[-1].kind is Kind.RESERVATION


def test_a_second_interrupt_while_saving_still_shows_the_cost(
    path: Path, clock: ControlledClock
) -> None:
    def interrupt(ledger: Path, cost: UnrecordedCost) -> None:
        raise KeyboardInterrupt

    clock.advance(seconds=1)
    model = ActingModel(lambda: clock.advance(seconds=-1), [_reply(USD)])
    with pytest.raises(UnsavedCostError) as raised:
        Gateway(path, clock, model, save=interrupt).call(REQUEST)
    assert "cost 200 micro-USD, which could not be settled (ClockBehindError: " in str(raised.value)
    assert "or saved (KeyboardInterrupt: )" in str(raised.value)


def test_a_cost_that_cannot_be_saved_ends_the_process_and_shows_the_call(
    path: Path, clock: ControlledClock
) -> None:
    clock.advance(seconds=1)

    def fail() -> None:
        clock.advance(seconds=-1)
        unrecorded_path(path).mkdir()  # Nothing can be appended to a folder.

    gateway = Gateway(path, clock, ActingModel(fail, [_reply(USD)]))
    with pytest.raises(SystemExit) as raised:
        gateway.call(REQUEST)
    assert isinstance(raised.value, UnsavedCostError)
    call_id = entries(path, clock)[-1].call_id
    assert f"call {call_id}, reserved at 2026-12-24T03:15:01.123456Z, cost 200 micro-USD" in str(
        raised.value.code
    )
    unrecorded_path(path).rmdir()
    clock.advance(seconds=2)
    assert_rejected(gateway, Reason.UNRECORDED_COST)
