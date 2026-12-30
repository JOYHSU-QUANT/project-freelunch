"""Appending entries through the ledger: what each one stores and what is refused."""

import dataclasses
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from freelunch.ledger import (
    ClockBehindError,
    Entry,
    Kind,
    Ledger,
    LedgerWriteError,
    Mark,
    OpenCall,
    RejectedEntryError,
    Spending,
    UnreadableLedgerError,
    UnrecordedLine,
    open_ledger,
)
from freelunch.ledger.schema import CURRENT_VERSION, TABLES, TRIGGERS
from freelunch.ledger.store import OVERRUN
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import raw

QUARTER = ["2026-10", "2026-11", "2026-12"]
LINE = UnrecordedLine("main.db.unrecorded", 3, "a" * 64)


def _cost(ledger: Ledger, micro_usd: int, months: list[str]) -> int:
    with ledger.write() as writer:
        return writer.other_cost(micro_usd, months)


def _correct(ledger: Ledger, original_id: int, micro_usd: int) -> int:
    with ledger.write() as writer:
        return writer.correct(original_id, micro_usd)


def _counted(ledger: Ledger, original_id: int) -> dict[str, int]:
    """Each month's total for an entry and its corrections."""
    ids = [original_id] + [
        entry.id
        for entry in ledger.entries()
        if entry.kind is Kind.CORRECTION and entry.original_id == original_id
    ]
    months = [ledger.months(id) for id in ids]
    return {month: sum(stored[month] for stored in months) for month in months[0]}


def test_every_kind_of_entry_stores_what_it_was_given(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.opening_spend(70, 20)
        writer.reserve("a", 10)
        settlement = writer.settle("a", 12, line=LINE, reason="found later")
        cost = writer.other_cost(9, ["2026-12"], reason="domain", conversion="EUR 8, ECB")
        writer.income(5, "2026-12", reason="sale", conversion="EUR 4, ECB")
        writer.refund(cost, 4, reason="returned", conversion="EUR 3, ECB")
        writer.credit_purchase(100, reason="credit", conversion="EUR 90, ECB")
        writer.correct(settlement, 9, line=LINE, reason="typo")
        writer.stop("s")
        writer.resume("r")
        writer.block("b")
        writer.lift("l")
    line = {"line_file": LINE.file, "line_number": LINE.number, "line_sha256": LINE.sha256}
    expected = [
        Entry(4, Kind.OPENING_SPEND, START, amount_micro_usd=70, daily_micro_usd=20),
        Entry(5, Kind.RESERVATION, START, "a", 10),
        Entry(6, Kind.SETTLEMENT, START, "a", 12, reason="found later", **line),  # type: ignore[arg-type]
        Entry(7, Kind.BLOCK, START, "a", 12, reserved_micro_usd=10, reason=OVERRUN),
        Entry(8, Kind.OTHER_COST, START, None, 9, reason="domain", conversion="EUR 8, ECB"),
        Entry(9, Kind.INCOME, START, None, 5, reason="sale", conversion="EUR 4, ECB"),
        Entry(
            10,
            Kind.REFUND,
            START,
            None,
            4,
            original_id=8,
            reason="returned",
            conversion="EUR 3, ECB",
        ),
        Entry(
            11, Kind.CREDIT_PURCHASE, START, None, 100, reason="credit", conversion="EUR 90, ECB"
        ),
        Entry(12, Kind.CORRECTION, START, None, -3, original_id=6, reason="typo", **line),  # type: ignore[arg-type]
        Entry(13, Kind.STOP, START, reason="s"),
        Entry(14, Kind.RESUME, START, reason="r"),
        Entry(15, Kind.BLOCK, START, reason="b"),
        Entry(16, Kind.LIFT, START, reason="l"),
    ]
    assert ledger.entries()[3:] == expected
    assert [ledger.months(id) for id in (6, 8, 9, 10, 12)] == [
        {"2026-12": 12},
        {"2026-12": 9},
        {"2026-12": 5},
        {"2026-12": 4},
        {"2026-12": -3},
    ]


def test_entries_survive_closing_the_ledger(path: Path, clock: ControlledClock) -> None:
    with open_ledger(path, clock) as ledger:
        _cost(ledger, 100, QUARTER)
        stored = ledger.entries()
    with open_ledger(path, clock, read_only=True) as ledger:
        assert ledger.mark is Mark.TEST
        assert ledger.entries() == stored
        assert ledger.months(4) == {"2026-10": 34, "2026-11": 33, "2026-12": 33}


def test_a_rejected_entry_undoes_its_whole_transaction(ledger: Ledger) -> None:
    before = ledger.entries()
    with pytest.raises(RejectedEntryError, match="no reservation"), ledger.write() as writer:
        writer.other_cost(9, ["2026-12"])
        writer.settle("unknown", 1)
    assert ledger.entries() == before
    assert ledger.months(4) == {}
    assert _cost(ledger, 1, ["2026-12"]) == 4


def test_catching_a_rejection_inside_the_transaction_still_undoes_it(ledger: Ledger) -> None:
    before = ledger.entries()
    with pytest.raises(RejectedEntryError, match="no reservation"), ledger.write() as writer:
        writer.reserve("a", 10)
        with pytest.raises(RejectedEntryError, match="no reservation"):
            writer.settle("b", 12)
        with pytest.raises(LedgerWriteError, match="had an entry rejected") as second:
            writer.stop("too late")
        assert isinstance(second.value.__cause__, RejectedEntryError)
    assert ledger.entries() == before


def test_catching_an_interrupt_inside_an_entry_still_undoes_the_transaction(
    ledger: Ledger,
) -> None:
    def interrupted() -> Iterator[str]:
        yield "2026-12"
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt), ledger.write() as writer:
        writer.stop("s")
        with pytest.raises(KeyboardInterrupt):
            writer.other_cost(5, interrupted())
    assert len(ledger.entries()) == 3


def test_an_error_of_the_caller_undoes_the_transaction_and_stays_as_it_is(ledger: Ledger) -> None:
    with pytest.raises(UnicodeDecodeError), ledger.write() as writer:
        writer.stop("s")
        b"\xff".decode()
    assert len(ledger.entries()) == 3


@pytest.mark.parametrize("step", ["no month", "too large", "wrong type"])
def test_catching_an_error_before_the_insert_still_undoes_the_transaction(
    ledger: Ledger, step: str
) -> None:
    cost = _cost(ledger, 5, ["2026-12"])
    error = TypeError if step == "wrong type" else RejectedEntryError
    with pytest.raises(error), ledger.write() as writer:
        writer.stop("s")
        with pytest.raises(error):
            if step == "no month":
                writer.other_cost(5, [])
            elif step == "too large":
                writer.correct(cost, 2**63)
            else:
                writer.other_cost(5, None)  # type: ignore[arg-type]
    assert [entry.id for entry in ledger.entries()] == [1, 2, 3, cost]


def test_a_writer_cannot_be_used_after_its_transaction(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.stop("kept")
    with pytest.raises(LedgerWriteError, match="has ended"):
        writer.stop("outside")
    assert ledger.entries()[-1].reason == "kept"


def test_an_amount_too_large_to_store_is_rejected(ledger: Ledger) -> None:
    with pytest.raises(RejectedEntryError, match="too large"), ledger.write() as writer:
        writer.reserve("a", 2**63)
    assert len(ledger.entries()) == 3


def test_a_second_settlement_is_rejected(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 10)
        writer.settle("a", 8)
    with pytest.raises(RejectedEntryError, match="already settled"), ledger.write() as writer:
        writer.settle("a", 8)


@pytest.mark.parametrize("reason", ["", "  \n"])
def test_a_control_without_a_reason_is_rejected(ledger: Ledger, reason: str) -> None:
    with pytest.raises(RejectedEntryError), ledger.write() as writer:
        writer.stop(reason)


def test_a_time_before_the_latest_entry_is_rejected(ledger: Ledger, clock: ControlledClock) -> None:
    clock.advance(microseconds=-1)
    with pytest.raises(ClockBehindError, match="earlier than the latest"):
        _cost(ledger, 1, ["2026-12"])
    clock.advance(microseconds=1)
    assert _cost(ledger, 1, ["2026-12"]) == 4


def test_a_whole_second_is_still_written_with_microseconds(
    ledger: Ledger, clock: ControlledClock
) -> None:
    clock.set("2027-01-01T00:00:00Z")
    _cost(ledger, 1, ["2027-01"])
    assert ledger.entries()[-1].written_at == "2027-01-01T00:00:00.000000Z"


@pytest.mark.parametrize(
    "now",
    [
        datetime(2027, 1, 1),  # noqa: DTZ001
        datetime(2027, 1, 1, tzinfo=timezone(timedelta(hours=8))),
    ],
    ids=["naive", "not UTC"],
)
def test_a_clock_that_is_not_utc_is_refused(
    ledger: Ledger, clock: ControlledClock, now: datetime
) -> None:
    clock.time = now
    with pytest.raises(ValueError, match="UTC"):
        _cost(ledger, 1, ["2027-01"])
    assert len(ledger.entries()) == 3


@pytest.mark.parametrize("amount", [1.0, True, "1", None])
def test_an_amount_that_is_not_an_integer_is_refused(ledger: Ledger, amount: object) -> None:
    with pytest.raises(TypeError, match="micro-USD"), ledger.write() as writer:
        writer.reserve("a", amount)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="micro-USD"), ledger.write() as writer:
        writer.opening_spend(5, amount)  # type: ignore[arg-type]
    cost = _cost(ledger, 5, ["2026-12"])
    with pytest.raises(TypeError, match="micro-USD"):
        _correct(ledger, cost, amount)  # type: ignore[arg-type]
    assert len(ledger.entries()) == 4


def test_writes_cannot_be_nested(ledger: Ledger) -> None:
    with ledger.write() as writer:
        with pytest.raises(LedgerWriteError, match="within a transaction"), ledger.write():
            pass
        writer.stop("kept")
    assert ledger.entries()[-1].reason == "kept"


@pytest.mark.parametrize("correct", [0, 1, 2, 99, 101, 102, 300])
def test_a_corrected_cost_counts_as_if_it_had_been_entered_correctly(
    ledger: Ledger, correct: int
) -> None:
    wrong = _cost(ledger, 100, QUARTER)
    _correct(ledger, wrong, correct)
    if correct:
        right = _cost(ledger, correct, QUARTER)
        assert _counted(ledger, wrong) == ledger.months(right)
    else:
        assert set(_counted(ledger, wrong).values()) == {0}


def test_repeated_corrections_append_differences_to_the_original(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    corrections = [_correct(ledger, cost, amount) for amount in (101, 7, 100)]
    entries = {entry.id: entry for entry in ledger.entries()}
    assert [entries[id].amount_micro_usd for id in corrections] == [1, -94, 93]
    assert {entries[id].original_id for id in corrections} == {cost}
    assert _counted(ledger, cost) == ledger.months(cost)


def test_a_correction_that_changes_nothing_needs_an_unrecorded_cost_line(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 10)
        settlement = writer.settle("a", 8)
    with pytest.raises(RejectedEntryError, match="zero correction"):
        _correct(ledger, settlement, 8)
    with ledger.write() as writer:
        writer.correct(settlement, 8, line=LINE)
    assert ledger.entries()[-1].amount_micro_usd == 0


def test_a_correction_below_zero_is_rejected(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 10)
        settlement = writer.settle("a", 8)
    with pytest.raises(RejectedEntryError, match="below zero"):
        _correct(ledger, settlement, -1)


@pytest.mark.parametrize(("cost", "blocks"), [(9, 0), (10, 0), (11, 1)])
def test_a_settlement_above_its_reservation_also_blocks(
    ledger: Ledger, cost: int, blocks: int
) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 10)
        settlement = writer.settle("a", cost)
    assert ledger.entries()[settlement - 1].kind is Kind.SETTLEMENT
    assert (
        ledger.entries()[settlement:]
        == [Entry(6, Kind.BLOCK, START, "a", cost, reserved_micro_usd=10, reason=OVERRUN)] * blocks
    )


@pytest.mark.parametrize(("cost", "blocks"), [(7, 0), (10, 0), (11, 1)])
def test_a_corrected_settlement_above_its_reservation_also_blocks(
    ledger: Ledger, cost: int, blocks: int
) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 10)
        settlement = writer.settle("a", 8)
        correction = writer.correct(settlement, cost)
    assert ledger.entries()[correction - 1].amount_micro_usd == cost - 8
    assert (
        ledger.entries()[correction:]
        == [Entry(7, Kind.BLOCK, START, "a", cost, reserved_micro_usd=10, reason=OVERRUN)] * blocks
    )


def test_income_can_be_refunded_and_corrected(ledger: Ledger) -> None:
    with ledger.write() as writer:
        income = writer.income(100, "2026-11")
        refund = writer.refund(income, 50)
        correction = writer.correct(income, 101)
    assert ledger.months(refund) == {"2026-11": 50}
    assert ledger.months(correction) == {"2026-11": 1}


def test_income_cannot_count_in_a_later_month(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.income(5, "2026-12")
    with pytest.raises(RejectedEntryError, match="2027-01"), ledger.write() as writer:
        writer.income(5, "2027-01")


def test_only_a_cost_of_several_months_can_count_in_later_ones(ledger: Ledger) -> None:
    cost = _cost(ledger, 4, ["2027-01", "2027-02"])
    assert ledger.months(cost) == {"2027-01": 2, "2027-02": 2}
    for months in (["2027-01"], ["2027-01", "2027-01"]):
        with pytest.raises(RejectedEntryError, match="paid in 2027-01 yet"):
            _cost(ledger, 4, months)


def test_a_preview_equals_what_is_then_stored(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    _correct(ledger, cost, 71)
    part = QUARTER[1:]
    with ledger.write() as writer:
        previews = [ledger.refund_months(cost, 20), ledger.refund_months(cost, 15, part)]
        refunds = [writer.refund(cost, 20), writer.refund(cost, 15, months=part)]
        assert [ledger.months(refund) for refund in refunds] == previews
        for original in (cost, *refunds):
            preview = ledger.correction_months(original, 50)
            assert ledger.months(writer.correct(original, 50)) == preview
            assert ledger.counted_months(original) == _counted(ledger, original)


@pytest.mark.parametrize("target", ["stop", "correction", "missing"])
def test_only_correctable_entries_can_be_corrected(ledger: Ledger, target: str) -> None:
    cost = _cost(ledger, 5, ["2026-12"])
    original = {"stop": 2, "correction": _correct(ledger, cost, 6), "missing": 99}[target]
    with pytest.raises(RejectedEntryError, match="can be corrected"):
        _correct(ledger, original, 7)


def test_a_refund_follows_the_proportions_of_its_original(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with ledger.write() as writer:
        full = writer.refund(cost, 100)
        half = writer.refund(cost, 50)
    assert ledger.months(full) == ledger.months(cost)
    assert ledger.months(half) == {"2026-10": 18, "2026-11": 16, "2026-12": 16}


def test_a_refund_for_part_of_the_period_uses_only_those_months(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with ledger.write() as writer:
        refund = writer.refund(cost, 20, months=["2026-12", "2026-11"])
    assert ledger.months(refund) == {"2026-11": 10, "2026-12": 10}


@pytest.mark.parametrize("months", [["2026-09"], ["2026-09", "2026-12"]])
def test_a_refund_for_a_month_the_original_does_not_cover_is_rejected(
    ledger: Ledger, months: list[str]
) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with pytest.raises(RejectedEntryError), ledger.write() as writer:
        writer.refund(cost, 20, months=months)


def test_a_settlement_with_its_refund_and_correction_counts_in_its_reservation_month(
    ledger: Ledger, clock: ControlledClock
) -> None:
    clock.set("2026-12-31T23:59:59.999999Z")
    with ledger.write() as writer:
        writer.reserve("a", 10)
    clock.set("2027-01-01T00:00:00Z")
    with ledger.write() as writer:
        settlement = writer.settle("a", 8)
        refund = writer.refund(settlement, 8)
        correction = writer.correct(settlement, 9)
    assert ledger.months(settlement) == {"2026-12": 8}
    assert ledger.months(refund) == {"2026-12": 8}
    assert ledger.months(correction) == {"2026-12": 1}


def test_a_corrected_refund_keeps_the_proportions_of_its_original(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with ledger.write() as writer:
        wrong = writer.refund(cost, 30, months=["2026-10", "2026-11"])
        writer.correct(wrong, 50)
        right = writer.refund(cost, 50, months=["2026-10", "2026-11"])
    assert _counted(ledger, wrong) == ledger.months(right)


@pytest.mark.parametrize(
    ("correct", "months"), [(0, [0, 0, 0]), (50, [17, 17, 16]), (300, [100, 100, 100])]
)
def test_a_refund_of_a_cost_corrected_to_zero_can_still_be_corrected(
    ledger: Ledger, correct: int, months: list[int]
) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with ledger.write() as writer:
        refund = writer.refund(cost, 30)
    _correct(ledger, cost, 0)
    _correct(ledger, refund, correct)
    assert list(_counted(ledger, refund).values()) == months


def test_a_refund_can_exceed_its_original_because_exchange_rates_move(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with ledger.write() as writer:
        refund = writer.refund(cost, 103, conversion="EUR 90, ECB")
    assert ledger.months(refund) == {"2026-10": 36, "2026-11": 34, "2026-12": 33}


def test_a_refund_cannot_itself_be_refunded(ledger: Ledger) -> None:
    cost = _cost(ledger, 100, QUARTER)
    with pytest.raises(RejectedEntryError, match="can be refunded"), ledger.write() as writer:
        writer.refund(writer.refund(cost, 30), 10)


def test_an_entry_cannot_be_changed_in_memory_either(ledger: Ledger) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        ledger.entries()[0].reason = "other"  # type: ignore[misc]


def test_entries_and_their_time_can_be_read_inside_the_transaction(
    ledger: Ledger, clock: ControlledClock
) -> None:
    with ledger.write() as writer:
        clock.advance(days=1)
        writer.reserve("a", 5)
        assert ledger.entries()[-1].call_id == "a"
        assert ledger.entries()[-1].written_at == writer.now == START
        assert ledger.counted_for_opening_spend("2026-12-24") == Spending(5, 5)


def test_a_late_clock_is_refused_before_adding_anything(
    ledger: Ledger, clock: ControlledClock
) -> None:
    before = ledger.entries()
    with ledger.write() as writer:
        writer.check_ready()
    assert ledger.entries() == before
    clock.advance(seconds=-1)
    with pytest.raises(ClockBehindError), ledger.write() as writer:
        writer.check_ready()


def test_counted_spending_puts_each_call_in_the_day_of_its_reservation(
    ledger: Ledger, clock: ControlledClock
) -> None:
    clock.set("2026-12-30T10:00:00Z")
    with ledger.write() as writer:
        writer.reserve("month", 1)
    clock.set("2026-12-31T23:59:59Z")
    with ledger.write() as writer:
        writer.reserve("open", 20)
        writer.reserve("settled", 300)
    clock.set("2027-01-01T00:00:00Z")
    with ledger.write() as writer:
        writer.settle("settled", 100)
        writer.reserve("next", 4000)
    assert ledger.counted_for_opening_spend("2026-12-31") == Spending(121, 120)
    assert ledger.counted_for_opening_spend("2026-12-30") == Spending(121, 1)
    assert ledger.counted_for_opening_spend("2027-01-01") == Spending(4000, 4000)
    assert ledger.counted_for_opening_spend("2027-01-02") == Spending(4000, 0)
    assert ledger.counted_for_opening_spend("2027-02-01") == Spending(0, 0)
    assert ledger.counted_for_opening_spend("2027-12-31") == Spending(0, 0)


def test_counted_spending_has_corrected_costs_in_full_and_no_refund(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 100)
        original = writer.settle("a", 100)
        writer.correct(original, 60)
        writer.reserve("b", 100)
        writer.correct(writer.settle("b", 10), 30)
    assert ledger.counted_for_opening_spend("2026-12-24") == Spending(90, 90)
    with ledger.write() as writer:
        writer.correct(original, 80)
        writer.refund(original, 50)
    assert ledger.counted_for_opening_spend("2026-12-24") == Spending(110, 110)


@pytest.mark.parametrize(
    ("corrections", "counted"),
    [([], 20), ([30], 30), ([200, 30], 30), ([10], 20), ([10, 15], 20), ([200, 10], 20)],
)
def test_limits_count_the_latest_cost_but_never_less_than_the_settlement(
    ledger: Ledger, corrections: list[int], counted: int
) -> None:
    with ledger.write() as writer:
        writer.opening_spend(1000, 500)
        writer.reserve("open", 7)
        writer.reserve("a", 300)
        settlement = writer.settle("a", 20)
        for micro_usd in corrections:
            writer.correct(settlement, micro_usd)
        writer.refund(settlement, 5)
    assert ledger.counted_for_limits("2026-12-24") == Spending(1007 + counted, 507 + counted)
    assert ledger.counted_for_limits("2026-12-25") == Spending(1007 + counted, 0)
    assert ledger.counted_for_limits("2027-01-01") == Spending(0, 0)


def test_counted_spending_has_only_opening_spend_besides_calls(
    ledger: Ledger, clock: ControlledClock
) -> None:
    with ledger.write() as writer:
        writer.opening_spend(70, 5)
        writer.opening_spend(3, 1)
        writer.correct(writer.other_cost(1000, ["2026-12"]), 2000)
        writer.income(1000, "2026-12")
        writer.credit_purchase(1000)
    assert ledger.counted_for_opening_spend("2026-12-24") == Spending(73, 6)
    assert ledger.counted_for_opening_spend("2026-12-25") == Spending(73, 0)


def test_a_control_is_active_until_a_later_entry_ends_it(ledger: Ledger) -> None:
    [_, first_stop, first_block] = ledger.entries()
    with ledger.write() as writer:
        writer.opening_spend(0, 0)
        writer.block("again")
    assert ledger.active(Kind.STOP) == [first_stop]
    assert ledger.active(Kind.BLOCK) == [first_block, ledger.entries()[-1]]
    with ledger.write() as writer:
        writer.lift("checked")
    assert ledger.active(Kind.STOP) == [first_stop]
    assert ledger.active(Kind.BLOCK) == []
    with ledger.write() as writer:
        writer.resume("checked")
        writer.stop("new")
    assert [entry.reason for entry in ledger.active(Kind.STOP)] == ["new"]


def test_a_ledger_without_any_stop_is_not_read_as_running(tmp_path: Path) -> None:
    only_created = tmp_path / "other.db"
    with raw(only_created) as connection:
        for statement in TABLES:
            connection.execute(statement)
        connection.execute("INSERT INTO metadata VALUES ('test', ?)", (CURRENT_VERSION,))
        for statement in TRIGGERS:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO entries (id, kind, written_at) VALUES (1, 'create', ?)", (START,)
        )
    with open_ledger(only_created, ControlledClock()) as ledger:
        with pytest.raises(UnreadableLedgerError, match="no stop entry"):
            ledger.active(Kind.STOP)


def test_a_call_is_open_until_it_is_settled(ledger: Ledger) -> None:
    with ledger.write() as writer:
        writer.reserve("a", 1)
        writer.reserve("b", 2)
        writer.reserve("c", 3)
        writer.settle("b", 5)  # Also adds a block with the call ID.
    assert ledger.open_calls() == [OpenCall("a", 1, START), OpenCall("c", 3, START)]
