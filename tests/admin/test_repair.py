"""Settling costs that a run could not write, from their file or by call ID."""

import hashlib
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from decimal import Decimal
from pathlib import Path

import pytest

from freelunch.admin import commands
from freelunch.admin.console import admin_lock
from freelunch.budget import Gateway, SettlementFailed
from freelunch.ledger import (
    Entry,
    Kind,
    UnrecordedCost,
    open_ledger,
    save_unrecorded_cost,
    unrecorded_path,
)
from freelunch.llm import Reply
from freelunch.state import LockHeldError, run_lock
from tests.admin.conftest import Human, refused
from tests.budget.conftest import REQUEST, ActingModel, open_for_calls
from tests.conftest import START, TickingClock
from tests.ledger.conftest import crash_during_a_write, dangling_link, entries, raw
from tests.worker import CRASH, exit_code, start_worker

FILE = "main.db.unrecorded"
REPAIR = ("repair", "main")


@pytest.fixture
def calls(path: Path, human: Human) -> Path:
    """The ledger with the open calls `a`, `b`, and `c`, as entries 4 to 6, 100 reserved each."""
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        for call_id in "abc":
            writer.reserve(call_id, 100)
    return path


def _save(path: Path, call_id: str, micro_usd: int, reason: str | None = None) -> None:
    save_unrecorded_cost(path, UnrecordedCost(call_id, micro_usd, START, reason))


def _damage(path: Path, text: bytes = b"cut off") -> None:
    with unrecorded_path(path).open("ab") as file:
        file.write(text + b"\n")


def _sha256(path: Path, number: int) -> str:
    line = unrecorded_path(path).read_bytes().split(b"\n")[number - 1]
    return hashlib.sha256(line).hexdigest()


def _settle(call_id: str, amount: str, *more: str) -> tuple[str, ...]:
    return ("settle", "main", "--call", call_id, "--amount-usd", amount, "--reason", "bill", *more)


def _new(path: Path, human: Human) -> list[tuple[Kind, str | None, int | None]]:
    """The kind, call, and amount of every entry after the reservations."""
    return [
        (entry.kind, entry.call_id, entry.amount_micro_usd)
        for entry in entries(path, human.clock)[6:]
    ]


# The whole file


def test_a_repair_settles_every_line_in_its_month_and_removes_the_file(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(calls, "a", 12, "no usable cost: None")
    _save(calls, "b", 0)
    first = _sha256(calls, 1)
    human.clock.set("2027-01-02T00:00:00Z")
    assert human.run(*REPAIR) == 0
    assert not unrecorded_path(calls).exists()
    assert entries(calls, human.clock)[6] == Entry(
        *(7, Kind.SETTLEMENT, "2027-01-02T00:00:00.000000Z", "a", 12),
        reason="no usable cost: None",
        line_file=FILE,
        line_number=1,
        line_sha256=first,
    )
    assert _new(calls, human)[1:] == [(Kind.SETTLEMENT, "b", 0)]
    with open_ledger(calls, human.clock) as ledger:
        assert ledger.months(7) == {"2026-12": 12}
    output = capsys.readouterr().out
    assert (
        f"Line 1: call 'a', reserved at '{START}', cost 0.000012, because 'no usable cost: None':"
        " to be settled, because the call is open" in output
    )
    assert f"Line 2: call 'b', reserved at '{START}', cost 0.000000: to be settled" in output
    assert "New settlements: 2. Then the file is removed." in output


@pytest.mark.parametrize(("cost", "blocks"), [(100, False), (101, True)])
def test_a_repaired_cost_above_its_reservation_shows_and_adds_a_block(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int, blocks: bool
) -> None:
    _save(calls, "a", cost)
    assert human.run(*REPAIR) == 0
    added = [(Kind.SETTLEMENT, "a", cost), (Kind.BLOCK, "a", cost)]
    assert _new(calls, human) == added[: 1 + blocks]
    shown = "New block: call 'a' would cost 0.000101 with 0.000100 reserved"
    assert (shown in capsys.readouterr().out) is blocks


def test_every_block_that_a_repair_adds_is_shown(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(calls, "a", 101)
    _save(calls, "b", 102)
    assert human.run(*REPAIR) == 0
    output = capsys.readouterr().out
    assert "New block: call 'a' would cost 0.000101 with 0.000100 reserved" in output
    assert "New block: call 'b' would cost 0.000102 with 0.000100 reserved" in output
    assert [kind for kind, _, _ in _new(calls, human)] == [Kind.SETTLEMENT, Kind.BLOCK] * 2


def test_a_line_equal_to_its_settlement_is_skipped(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(2):  # The second line equals what the first one settles.
        _save(calls, "a", 12)
    _save(calls, "b", 5)
    with open_ledger(calls, human.clock) as ledger, ledger.write() as writer:
        settlement = writer.settle("b", 5)
        writer.correct(settlement, 7)  # A later correction is no reason to ask.
    assert human.run(*REPAIR) == 0
    assert _new(calls, human)[2:] == [(Kind.SETTLEMENT, "a", 12)]
    output = capsys.readouterr().out
    assert output.count("nothing to do, because the call is settled") == 2
    assert "New settlements: 1. Then the file is removed." in output


def test_every_line_that_needs_a_human_is_listed_and_nothing_is_written(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(calls, "a", 12)
    _damage(calls, b"\x00" * 300)
    _save(calls, "a", 13)
    _save(calls, "b", 2**63)
    save_unrecorded_cost(calls, UnrecordedCost("c", 1, "\x1b[2J"))
    assert refused(human, *REPAIR)
    [output, error] = capsys.readouterr()
    assert "reserved at '\\x1b[2J'" in output  # It cannot clear the screen.
    assert "WARNING" not in output  # A line may still settle the open calls.
    assert "the file is removed" not in output
    lines = [line for line in output.splitlines() if line.startswith("Line ")]
    assert [line.rsplit("because ")[-1] for line in lines] == [
        "the call is open",
        "it is damaged",
        "the call is settled at another cost",
        "the cost is too large to store",
        "the ledger has another time for this call",
    ]
    assert repr(b"\x00" * 200) in lines[1]
    assert repr(b"\x00" * 201) not in lines[1]
    assert "settle with --line for each of these lines: 2, 3, 4, 5" in error


def test_the_largest_cost_the_ledger_can_store_is_settled(calls: Path, human: Human) -> None:
    _save(calls, "a", 2**63 - 1)
    assert human.run(*REPAIR) == 0
    assert _new(calls, human)[0] == (Kind.SETTLEMENT, "a", 2**63 - 1)


def test_open_calls_without_a_line_are_shown_before_the_file_is_removed(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    unrecorded_path(calls).touch()  # The disk was too full for even one byte.
    assert human.run(*REPAIR) == 0
    assert not unrecorded_path(calls).exists()
    output = capsys.readouterr().out
    assert "with 0 lines" in output
    assert "WARNING: no line settles these calls" in output
    for call_id in "abc":
        assert f"Open call '{call_id}', reserved at {START}: 0.000100 reserved" in output


def test_without_other_open_calls_there_is_no_warning(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    for call_id in "abc":
        _save(calls, call_id, 1)
    assert human.run(*REPAIR) == 0
    assert "WARNING" not in capsys.readouterr().out


def test_a_repair_without_a_file_is_refused(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(human, *REPAIR)
    assert "use settle for a call without a line" in capsys.readouterr().err


def test_a_file_that_cannot_be_read_is_never_removed(calls: Path, human: Human) -> None:
    dangling_link(unrecorded_path(calls))
    assert human.run(*REPAIR) == 1
    assert human.prompts == 0
    assert os.path.lexists(unrecorded_path(calls))


def test_a_repair_needs_a_yes(calls: Path, human: Human) -> None:
    _save(calls, "a", 12)
    before = calls.read_bytes()
    human.answer = "no"
    assert human.run(*REPAIR) == 1
    assert human.prompts == 1
    assert calls.read_bytes() == before
    assert unrecorded_path(calls).exists()


def test_a_repair_needs_a_terminal(calls: Path, human: Human) -> None:
    _save(calls, "a", 12)
    assert commands.main(REPAIR, human.clock, interactive=lambda: False, ask=human.ask) == 1
    assert human.prompts == 0
    assert _new(calls, human) == []


@pytest.mark.parametrize("lock", [run_lock, admin_lock])
def test_a_repair_needs_both_locks(
    calls: Path, human: Human, lock: Callable[[Path], AbstractContextManager[None]]
) -> None:
    _save(calls, "a", 12)
    with lock(calls):
        assert human.run(*REPAIR) == 1
    assert _new(calls, human) == []
    assert unrecorded_path(calls).exists()
    assert human.run(*REPAIR) == 0


@pytest.mark.parametrize("change", ["file", "ledger"])
def test_a_change_while_the_human_reads_refuses_the_repair(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    def act() -> None:
        if change == "file":
            _save(calls, "b", 5)
        else:
            assert human.run("stop", "main", "--reason", "emergency") == 0

    _save(calls, "a", 12)
    human.at_prompt = act
    assert human.run(*REPAIR) == 1
    assert "has changed" in capsys.readouterr().err
    assert all(kind is Kind.STOP for kind, _, _ in _new(calls, human))
    assert unrecorded_path(calls).exists()


def test_a_file_that_cannot_be_removed_is_reported_and_the_repair_can_be_repeated(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(path: Path) -> None:
        assert len(_new(calls, human)) == 1  # It is removed only after the settlement.
        for lock in (run_lock, admin_lock):
            with pytest.raises(LockHeldError), lock(calls):
                pass
        raise PermissionError(13, "in use")

    _save(calls, "a", 12)
    assert human.run(*REPAIR, remove=fail) == 1
    error = capsys.readouterr().err
    assert "every line is handled, but" in error
    assert "(in use); run repair again" in error
    assert human.run(*REPAIR) == 0
    assert _new(calls, human) == [(Kind.SETTLEMENT, "a", 12)]
    assert not unrecorded_path(calls).exists()


def test_a_repair_rolls_back_an_interrupted_write_first(calls: Path, human: Human) -> None:
    _save(calls, "a", 12)
    assert exit_code(start_worker(crash_during_a_write, str(calls.resolve()), START)) == CRASH
    assert human.run(*REPAIR) == 0
    assert _new(calls, human) == [(Kind.SETTLEMENT, "a", 12)]


def test_all_lines_are_settled_in_one_transaction(calls: Path) -> None:
    human = Human(TickingClock())
    _save(calls, "a", 12)
    _save(calls, "b", 5)
    assert human.run(*REPAIR) == 0
    [first, second] = entries(calls, human.clock)[6:]
    assert first.written_at == second.written_at


def test_a_cost_that_the_gateway_could_not_settle_is_repaired(path: Path, human: Human) -> None:
    open_for_calls(path, human.clock)
    with raw(path) as other:
        reply = Reply("hello", "fake/small", 3, 4, Decimal("0.002"))
        model = ActingModel(lambda: other.execute("BEGIN IMMEDIATE"), [reply])
        outcome = Gateway(path, human.clock, model, busy_seconds=0).call(REQUEST)
    assert isinstance(outcome, SettlementFailed)
    assert human.run(*REPAIR) == 0
    [settlement, block] = entries(path, human.clock)[-2:]
    assert (settlement.call_id, settlement.amount_micro_usd) == (outcome.call.call_id, 2000)
    assert block.kind is Kind.BLOCK


# Lines that need a human


def test_a_damaged_line_is_settled_by_hand_and_then_skipped(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls)
    _save(calls, "b", 5)
    sha256 = _sha256(calls, 1)
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 0
    shown = f"Line 1: starts with b'cut off', SHA-256 {sha256}: needs a human"
    assert shown in capsys.readouterr().out
    assert entries(calls, human.clock)[-1] == Entry(
        *(7, Kind.SETTLEMENT, START, "a", 12),
        reason="bill",
        line_file=FILE,
        line_number=1,
        line_sha256=sha256,
    )
    assert human.run(*REPAIR) == 0
    assert "nothing to do, because entry 7 handles this line" in capsys.readouterr().out
    assert _new(calls, human)[1:] == [(Kind.SETTLEMENT, "b", 5)]
    assert not unrecorded_path(calls).exists()


def test_a_change_after_the_shown_start_of_a_damaged_line_refuses_to_settle_it(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    def change() -> None:
        unrecorded_path(calls).write_bytes(b"x" * 200 + b"new\n")

    _damage(calls, b"x" * 200 + b"old")
    human.at_prompt = change
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 1
    assert "has changed" in capsys.readouterr().err
    assert _new(calls, human) == []


def test_an_identical_line_elsewhere_in_the_file_is_not_handled(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls)
    _damage(calls)
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 0
    assert human.run(*REPAIR) == 1
    assert "each of these lines: 2" in capsys.readouterr().err


def test_a_changed_line_is_not_handled(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls)
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 0
    unrecorded_path(calls).write_bytes(b"cut\n")
    assert human.run(*REPAIR) == 1
    assert "each of these lines: 1" in capsys.readouterr().err


def test_a_line_that_looks_like_one_of_an_earlier_file_is_not_handled(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls, b"\x00" * 50)
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 0
    assert human.run(*REPAIR) == 0
    with open_ledger(calls, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("later", 100)
    _damage(calls, b"\x00" * 50)
    assert refused(human, *REPAIR)
    assert "each of these lines: 1" in capsys.readouterr().err


@pytest.mark.parametrize("damaged", [True, False])
def test_a_line_whose_call_is_settled_correctly_closes_with_a_zero_correction(
    calls: Path, human: Human, damaged: bool
) -> None:
    with open_ledger(calls, human.clock) as ledger, ledger.write() as writer:
        writer.settle("a", 12)
    if damaged:
        _damage(calls)
    else:
        _save(calls, "a", 13)
    sha256 = _sha256(calls, 1)
    assert human.run(*_settle("a", "0.000012", "--line", "1")) == 0
    assert entries(calls, human.clock)[-1] == Entry(
        *(8, Kind.CORRECTION, START),
        amount_micro_usd=0,
        original_id=7,
        reason="bill",
        line_file=FILE,
        line_number=1,
        line_sha256=sha256,
    )
    assert human.run(*REPAIR) == 0
    assert not unrecorded_path(calls).exists()


def test_a_line_whose_call_is_settled_wrongly_corrects_it(calls: Path, human: Human) -> None:
    with open_ledger(calls, human.clock) as ledger, ledger.write() as writer:
        writer.settle("a", 12)
    _save(calls, "a", 150)
    assert human.run(*_settle("a", "0.00015", "--line", "1")) == 0
    assert _new(calls, human)[1:] == [(Kind.CORRECTION, None, 138), (Kind.BLOCK, "a", 150)]
    assert entries(calls, human.clock)[7].line_number == 1
    assert human.run(*REPAIR) == 0


def test_a_cost_too_large_to_store_is_settled_by_hand(calls: Path, human: Human) -> None:
    _save(calls, "a", 2**63)
    assert human.run(*_settle("a", "0.00001", "--line", "1")) == 0
    assert human.run(*REPAIR) == 0
    assert _new(calls, human) == [(Kind.SETTLEMENT, "a", 10)]


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (_settle("b", "0.00001", "--line", "1"), "a repair needs no help with this. Line 1: call"),
        (_settle("b", "0.00001", "--line", "2"), "line 2 is for call 'a'"),
        (_settle("b", "0.00001", "--line", "6"), "has no line 6"),
        (_settle("a", "0.00001", "--line", "3"), "run backup, then restore from that backup"),
        (_settle("z", "0.00001", "--line", "3"), "run backup, then restore from that backup"),
        (_settle("z", "0.00001", "--line", "5"), "if no call fits the line, run backup, then"),
        (_settle("z", "0.00001"), "the ledger has no call 'z'; if a restore left it out"),
    ],
)
def test_a_line_or_call_that_does_not_fit_is_refused(
    calls: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
    error: str,
) -> None:
    _save(calls, "a", 12)
    _save(calls, "a", 13)
    _save(calls, "z\x1b[2J", 1)
    _damage(calls)
    _damage(calls)
    assert refused(human, *arguments)
    [output, message] = capsys.readouterr()
    assert error in message
    assert "\x1b" not in output + message  # A line cannot clear the screen.


def test_a_line_whose_call_the_ledger_lacks_refuses_the_repair(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls)
    _save(calls, "a", 12)
    _save(calls, "z", 1)
    _save(calls, "y", 1)
    assert refused(human, *REPAIR)
    [output, error] = capsys.readouterr()
    assert "Line 3: call 'z'" in output
    assert "cannot be handled in this ledger, because the ledger does not have this" in output
    assert "run backup, then restore from that backup" in error
    assert "the calls of these lines: 3, 4\n" in error


def test_a_line_with_another_time_is_settled_by_hand(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    save_unrecorded_cost(calls, UnrecordedCost("a", 5, "2026-12-23T00:00:00.000000Z"))
    assert human.run(*_settle("a", "0.000005", "--line", "1")) == 0
    assert "WARNING" not in capsys.readouterr().out
    assert human.run(*REPAIR) == 0


def test_an_intact_line_is_shown_without_naming_its_call(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(calls, "a", 2**63)
    assert refused(human, "settle", "main", "--line", "1")
    [output, error] = capsys.readouterr()
    assert "Line 1: call 'a'" in output
    assert "WARNING" not in output
    assert "Open call 'a'" in output
    assert "needs --call and" in error


def test_a_line_without_a_file_is_refused(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(human, *_settle("a", "0.00001", "--line", "1"))
    assert "cannot read" in capsys.readouterr().err


# Calls without a line


def test_a_call_is_settled_by_its_id_in_its_month(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.clock.set("2027-01-02T00:00:00Z")
    assert human.run(*_settle("a", "0.00001")) == 0
    assert entries(calls, human.clock)[-1] == Entry(
        *(7, Kind.SETTLEMENT, "2027-01-02T00:00:00.000000Z", "a", 10), reason="bill"
    )
    output = capsys.readouterr().out
    assert f"Open call 'a', reserved at {START}: 0.000100 reserved" in output
    assert "Open call 'b'" not in output
    assert "New settlement of call 'a': 0.000010, because 'bill'" in output
    assert "  2026-12: 0.000010" in output
    assert "--line" not in output


@pytest.mark.parametrize(("amount", "blocks"), [("0.0001", False), ("0.000101", True)])
def test_a_cost_stated_above_the_reservation_shows_and_adds_a_block(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str], amount: str, blocks: bool
) -> None:
    assert human.run(*_settle("a", amount)) == 0
    kinds = [kind for kind, _, _ in _new(calls, human)]
    assert kinds == [Kind.SETTLEMENT, Kind.BLOCK][: 1 + blocks]
    output = capsys.readouterr().out
    for shown in (
        "New block: call 'a' would cost 0.000101 with 0.000100 reserved",
        "WARNING: the limits will count this whole amount even if you correct it later",
    ):
        assert (shown in output) is blocks


def test_a_settled_call_is_corrected_by_its_id(calls: Path, human: Human) -> None:
    assert human.run(*_settle("a", "0.00001")) == 0
    assert human.run(*_settle("a", "0.00003")) == 0
    assert entries(calls, human.clock)[7:] == [
        Entry(*(8, Kind.CORRECTION, START), amount_micro_usd=20, original_id=7, reason="bill")
    ]


def test_a_settled_call_at_the_stated_cost_needs_no_correction(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*_settle("a", "0.00001")) == 0
    assert refused(human, *_settle("a", "0.00001"))
    assert "entry 7 already counts as 0.000010" in capsys.readouterr().err


def test_a_converted_correction_only_prevents_another_cost(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(calls, human.clock) as ledger, ledger.write() as writer:
        settlement = writer.settle("a", 50)
        writer.correct(settlement, 40, conversion="ECB")
    _damage(calls)
    assert refused(human, *_settle("a", "0.00001", "--line", "1"))
    assert "needs --conversion, with the correct command" in capsys.readouterr().err
    assert human.run(*_settle("a", "0.00004", "--line", "1")) == 0


def test_without_a_call_the_open_ones_are_listed(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*_settle("a", "0.00001")) == 0
    capsys.readouterr()
    assert refused(human, "settle", "main")
    lines = [line for line in capsys.readouterr().out.splitlines() if "Open call" in line]
    assert [line[:13] for line in lines] == ["Open call 'b'", "Open call 'c'"]
    for call_id in "bc":
        assert human.run(*_settle(call_id, "0")) == 0
    assert refused(human, "settle", "main")
    assert "No call is open" in capsys.readouterr().out


def test_without_an_amount_the_line_and_its_call_are_shown(
    calls: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _damage(calls)
    assert refused(human, "settle", "main", "--line", "1")
    assert "Line 1: starts with b'cut off'" in capsys.readouterr().out
    assert refused(human, "settle", "main", "--call", "a")
    [output, error] = capsys.readouterr()
    assert "Open call 'a'" in output
    assert "name it with --line" in output  # The file exists.
    assert "needs --call and --amount-usd and --reason" in error


# Opening spend


WARNING = "WARNING: opening spend was entered after this call and may have left out more for it"
JANUARY = "2027-01-15T00:00:00Z"  # Unlike `START`, a later month can be in the same year.


@pytest.fixture
def january(path: Path, human: Human) -> Path:
    """The ledger with the open call `a` of `JANUARY` as entry 4, 100 reserved."""
    human.clock.set(JANUARY)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 100)
    return path


@pytest.mark.parametrize(
    ("amount", "entered", "warned"),
    [
        ("0.00001", JANUARY, True),
        ("0.0001", JANUARY, False),
        ("0.00001", "2027-02-01T00:00:00Z", False),
        ("0.00001", "2028-01-15T00:00:00Z", False),
        ("0.00001", None, False),
    ],
)
@pytest.mark.parametrize("change", ["settle an open call", "settle a settled call", "correct"])
def test_lowering_a_call_that_opening_spend_left_out_warns(
    january: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    change: str,
    amount: str,
    entered: str | None,
    warned: bool,
) -> None:
    with open_ledger(january, human.clock) as ledger:
        if change != "settle an open call":
            with ledger.write() as writer:
                writer.settle("a", 99)
        if entered:
            human.clock.set(entered)
            with ledger.write() as writer:
                writer.opening_spend(0, 0)
    arguments = _settle("a", amount)
    if change == "correct":
        arguments = ("correct", "main", "--original", "5", *arguments[4:])
    assert human.run(*arguments) == 0
    output = capsys.readouterr().out
    assert (WARNING in output) is warned
    lowered_by = "0.000090" if change == "settle an open call" else "0.000089"
    assert (f"up to {lowered_by} uncounted" in output) is warned


@pytest.mark.parametrize(
    ("now", "remedy"),
    [
        ("2027-01-31T23:59:59Z", "stop, then run opening-spend again"),
        ("2027-02-01T00:00:00Z", "compare '2027-01' with the provider's total and enter"),
        ("2028-01-15T00:00:00Z", "compare '2027-01' with the provider's total and enter"),
    ],
)
def test_the_warning_says_how_to_fill_the_gap_in_the_month_of_the_call(
    january: Path, human: Human, capsys: pytest.CaptureFixture[str], now: str, remedy: str
) -> None:
    with open_ledger(january, human.clock) as ledger, ledger.write() as writer:
        writer.opening_spend(0, 0)
    human.clock.set(now)
    assert human.run(*_settle("a", "0.00001")) == 0
    assert f"up to 0.000090 uncounted; {remedy}" in capsys.readouterr().out


def test_opening_spend_before_the_call_did_not_leave_it_out(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.opening_spend(0, 0)
        writer.reserve("a", 100)
    assert human.run(*_settle("a", "0.00001")) == 0
    assert WARNING not in capsys.readouterr().out
