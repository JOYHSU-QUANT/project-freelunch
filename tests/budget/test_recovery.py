"""Settling the calls of an interrupted run before the next one."""

from pathlib import Path

import pytest

from freelunch.budget import Answered, Gateway, Reason, Rejected
from freelunch.ledger import (
    Kind,
    Mark,
    OpenCall,
    UnrecordedCost,
    create_ledger,
    ledger_path,
    open_ledger,
    save_unrecorded_cost,
)
from freelunch.llm import FakeModel
from tests.budget.conftest import REQUEST, RESERVED, crash_during_a_call, open_for_calls
from tests.conftest import START, ControlledClock, TickingClock
from tests.ledger.conftest import entries
from tests.worker import CRASH, exit_code, start_worker


@pytest.fixture
def calls(path: Path, clock: ControlledClock) -> list[OpenCall]:
    """Two open calls of an earlier run, and a settled one."""
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 1000)
        writer.reserve("b", 100)
        writer.settle("b", 50)
        writer.reserve("c", 200)
    return [OpenCall("a", 1000, START), OpenCall("c", 200, START)]


def _rejection(gateway: Gateway) -> Reason:
    result = gateway.recover()
    assert isinstance(result, Rejected)
    return result.reason


def test_open_calls_are_settled_at_their_reservations_in_their_month(
    path: Path, clock: ControlledClock, gateway: Gateway, calls: list[OpenCall]
) -> None:
    clock.set("2027-01-02T00:00:00Z")
    assert gateway.recover() == calls
    settled = entries(path, clock)[-2:]
    assert [(entry.kind, entry.call_id, entry.amount_micro_usd) for entry in settled] == [
        (Kind.SETTLEMENT, "a", 1000),
        (Kind.SETTLEMENT, "c", 200),
    ]
    assert {entry.reason for entry in settled} == {"the run ended before this call was settled"}
    with open_ledger(path, clock) as ledger:
        assert [ledger.months(entry.id) for entry in settled] == [
            {"2026-12": 1000},
            {"2026-12": 200},
        ]
        assert not ledger.active(Kind.BLOCK)


def test_recovery_can_be_repeated(
    path: Path, clock: ControlledClock, gateway: Gateway, calls: list[OpenCall]
) -> None:
    gateway.recover()
    before = path.read_bytes()
    assert gateway.recover() == []
    assert path.read_bytes() == before


@pytest.mark.parametrize("reason", [Reason.STOPPED, Reason.BLOCKED, Reason.UNRECORDED_COST])
def test_nothing_is_recovered_while_a_run_may_not_start(
    path: Path, clock: ControlledClock, gateway: Gateway, calls: list[OpenCall], reason: Reason
) -> None:
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        if reason is Reason.STOPPED:
            writer.stop("checking")
        elif reason is Reason.BLOCKED:
            writer.block("checking")
        else:
            save_unrecorded_cost(path, UnrecordedCost("a", 5, START))
    before = path.read_bytes()
    assert _rejection(gateway) is reason
    assert path.read_bytes() == before


def test_a_ledger_that_cannot_be_used_refuses_recovery(
    path: Path, clock: ControlledClock, gateway: Gateway
) -> None:
    with open_ledger(path, clock) as ledger, ledger.write():
        busy = Gateway(path, clock, FakeModel(), busy_seconds=0)
        assert _rejection(busy) is Reason.LEDGER_BUSY
    clock.advance(seconds=-1)
    assert _rejection(gateway) is Reason.CLOCK_BEHIND  # Even with nothing to settle.
    path.unlink()
    assert _rejection(gateway) is Reason.UNREADABLE_LEDGER


def test_all_calls_are_settled_in_one_transaction(path: Path, calls: list[OpenCall]) -> None:
    clock = TickingClock()
    assert Gateway(path, clock, FakeModel()).recover() == calls
    [first, second] = entries(path, clock)[-2:]
    assert first.written_at == second.written_at


def test_a_failed_write_settles_nothing_and_refuses_the_run(
    path: Path, gateway: Gateway, calls: list[OpenCall]
) -> None:
    before = path.read_bytes()
    path.chmod(0o444)
    assert _rejection(gateway) is Reason.LEDGER_WRITE_FAILED
    path.chmod(0o644)
    assert path.read_bytes() == before


def test_a_ledger_with_the_wrong_mark_is_not_recovered(clock: ControlledClock) -> None:
    live = ledger_path("live")
    live.parent.mkdir()
    create_ledger(live, clock, Mark.LIVE)
    open_for_calls(live, clock)
    assert _rejection(Gateway(live, clock, FakeModel())) is Reason.MARK_MISMATCH


def test_a_call_that_a_crash_interrupted_is_recovered_and_the_next_one_works(
    path: Path, gateway: Gateway
) -> None:
    assert exit_code(start_worker(crash_during_a_call, str(path.resolve()))) == CRASH
    recovered = gateway.recover()
    assert isinstance(recovered, list)
    [call] = recovered
    assert call.reserved_micro_usd == RESERVED
    assert isinstance(gateway.call(REQUEST), Answered)
