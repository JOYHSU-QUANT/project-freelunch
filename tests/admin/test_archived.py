"""Opening spend with costs in archived unrecorded-cost files."""

import hashlib
from pathlib import Path

import pytest

from freelunch.admin.inputs import micro_usd
from freelunch.ledger import (
    UnrecordedCost,
    UnrecordedLine,
    open_ledger,
    save_unrecorded_cost,
    unrecorded_path,
)
from tests.admin.conftest import Human, refused, spending
from tests.budget.conftest import open_for_calls
from tests.conftest import START

YESTERDAY = "2026-12-23T23:59:59.999999Z"
TODAY = "2026-12-24T00:00:00.000000Z"
NOVEMBER = "2026-11-30T23:59:59.999999Z"
OLDER = "main.db.archive-20261130T235959999999Z"
NEWER = "main.db.archive-20261224T031500123456Z"  # At START.


def _archive(path: Path, name: str, *costs: UnrecordedCost) -> Path:
    """An archived unrecorded-cost file with these costs."""
    ledger = path.with_name(name)
    unrecorded_path(ledger).touch()
    for cost in costs:
        save_unrecorded_cost(ledger, cost)
    return unrecorded_path(ledger)


def _spend(month: str, day: str, *lines: str) -> tuple[str, ...]:
    options = [option for line in lines for option in ("--archived-line", line)]
    totals = ("--month-total-usd", month, "--day-total-usd", day)
    return ("opening-spend", "main", *totals, *options)


def test_archived_costs_are_shown_by_the_month_of_their_reservation(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    old = UnrecordedCost("a", 7, NOVEMBER, "no usable cost: None")
    _archive(path, OLDER, old, UnrecordedCost("d", 1, NOVEMBER))
    _archive(path, NEWER, UnrecordedCost("c", 200, TODAY), UnrecordedCost("b", 10, YESTERDAY))
    assert refused(human, "opening-spend", "main")
    shown = capsys.readouterr().out.splitlines()
    first = shown.index("Archived costs of 2026-11, 0.000008 in total:")
    assert shown[first + 1 :] == [
        f"  {OLDER}.unrecorded:1: call 'a', reserved at '{NOVEMBER}', cost 0.000007, because"
        " 'no usable cost: None'",
        f"  {OLDER}.unrecorded:2: call 'd', reserved at '{NOVEMBER}', cost 0.000001",
        "Archived costs of 2026-12, 0.000210 in total:",
        f"  {NEWER}.unrecorded:1: call 'c', reserved at '{TODAY}', cost 0.000200",
        f"  {NEWER}.unrecorded:2: call 'b', reserved at '{YESTERDAY}', cost 0.000010",
        "The ledger lacks 0.000210 of these for this month and 0.000200 for today. Add what the"
        " provider's totals lack to the totals you enter. For a test ledger, enter what is already"
        " counted plus these, unless an earlier opening spend includes them.",
        "Enter what the ledger lacks for earlier months with other-cost, but use settle for a call"
        " that is open in this ledger.",
    ]


@pytest.mark.parametrize(
    ("month", "day", "warned"),
    [
        ("0.00021", "0.0002", []),
        ("0.000209", "0.0002", ["month"]),
        ("0.00021", "0.000199", ["day"]),
        ("0", "0", ["month", "day"]),
    ],
)
def test_a_total_below_the_archived_costs_warns(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    month: str,
    day: str,
    warned: list[str],
) -> None:
    _archive(path, NEWER, UnrecordedCost("b", 10, YESTERDAY), UnrecordedCost("c", 200, TODAY))
    assert human.run(*_spend(month, day)) == 0
    output = capsys.readouterr().out
    for period in ("month", "day"):
        warning = f"WARNING: opening spend for the {period} would be"
        assert (warning in output) is (period in warned)
    assert spending(path, human.clock) == (micro_usd(month), micro_usd(day))


def test_costs_of_only_this_month_or_only_earlier_ones_show_only_their_advice(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    this_month, earlier = "for this month and", "for earlier months with other-cost"
    file = _archive(path, NEWER, UnrecordedCost("b", 10, YESTERDAY))
    assert refused(human, "opening-spend", "main")
    output = capsys.readouterr().out
    assert this_month in output
    assert earlier not in output
    file.unlink()
    _archive(path, NEWER, UnrecordedCost("a", 10, NOVEMBER))
    assert refused(human, "opening-spend", "main")
    output = capsys.readouterr().out
    assert this_month not in output
    assert earlier in output


def test_the_same_month_of_another_year_is_not_this_month(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(path, NEWER, UnrecordedCost("a", 10, "2025-12-24T00:00:00.000000Z"))
    assert refused(human, "opening-spend", "main")
    assert "for this month and" not in capsys.readouterr().out


def test_archived_files_without_costs_or_a_ledger_are_listed(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = _archive(path, OLDER)
    path.with_name(OLDER).touch()
    path.with_name(f"{OLDER}-journal").touch()
    separated = path.with_name(f"{NEWER}-journal")
    separated.touch()
    assert human.run(*_spend("0", "0")) == 0
    output = capsys.readouterr().out
    assert f"Archived without any costs: {empty}" in output
    assert f"Archived without its ledger: {separated}" in output
    assert output.count("Archived without its ledger") == 1


def test_an_archived_call_that_the_ledger_has_is_shown_as_open_or_settled(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger:
        with ledger.write() as writer:
            for call in ("open", "settled", "other"):
                writer.reserve(call, 9)
        with ledger.write() as writer:
            entry = writer.settle("settled", 3)
            writer.correct(entry, 7)
    costs = [UnrecordedCost(call, 5, START) for call in ("open", "settled", "missing")]
    _archive(path, NEWER, *costs, UnrecordedCost("other", 5, NOVEMBER))
    assert refused(human, "opening-spend", "main")
    has = ". This ledger has the call, "
    output = capsys.readouterr().out
    assert "The ledger lacks 0.000005 of these for this month and 0.000005 for today." in output
    shown = [line for line in output.splitlines() if NEWER in line]
    # The ledger reserved `other` at another time, so that line is about another call.
    assert [line.partition("0.000005")[2] for line in shown] == [
        "",
        f"{has}open and counted as its reservation",
        f"{has}settled by entry {entry}, now at 0.000007",
        "",
    ]


def test_an_archived_cost_that_counted_calls_cancel_out_warns_until_it_is_entered(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("counted", 50)
        writer.stop("test")
    _archive(path, NEWER, UnrecordedCost("missing", 10, START))
    assert human.run(*_spend("0.00001", "0.00001")) == 0
    output = capsys.readouterr().out
    for period in ("month", "day"):
        assert (
            f"WARNING: opening spend for the {period} would be 0.000000 in all, below the 0.000010"
            in output
        )
    for _ in range(2):  # Once it is entered, repeating the same totals does not warn.
        assert human.run(*_spend("0.00006", "0.00006")) == 0
        output = capsys.readouterr().out
        assert "WARNING: opening spend" not in output
        assert "Already entered" not in output  # Only for earlier months.
    human.clock.advance(seconds=86_400)
    assert human.run(*_spend("0.00006", "0")) == 0
    assert "WARNING: opening spend" not in capsys.readouterr().out


def test_opening_spend_before_an_archived_call_does_not_hold_its_cost(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*_spend("0.0001", "0.0001")) == 0
    later = "main.db.archive-20261224T050000000000Z"
    _archive(path, later, UnrecordedCost("missing", 10, "2026-12-24T04:00:00.000000Z"))
    human.clock.set("2026-12-24T06:00:00.000000Z")
    capsys.readouterr()
    assert human.run(*_spend("0.0001", "0.0001")) == 0  # The provider did not show the call yet.
    output = capsys.readouterr().out
    for period in ("month", "day"):
        assert (
            f"WARNING: opening spend for the {period} after {START} would be"
            f" 0.000000 in all, below the 0.000010 of archived costs after {START} that"
        ) in output
    for _ in range(2):
        assert human.run(*_spend("0.00011", "0.00011")) == 0
        assert "WARNING" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("archive", "first", "warned"),
    [
        ("main.db.archive-20261224T050000000000Z", START, True),
        ("main.db.archive-20261224T050000000000Z", "2026-12-24T05:00:00.000000Z", False),
        ("main.db.archive-old", "2026-12-24T05:00:00.000000Z", True),  # Archived at any time.
    ],
)
def test_a_stated_day_counts_as_the_latest_time_that_the_call_can_have(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    archive: str,
    first: str,
    warned: bool,
) -> None:
    human.clock.set(first)
    assert human.run(*_spend("0.0001", "0.0001")) == 0
    file = _archive(path, archive)
    file.write_bytes(b"cut off\n")
    human.clock.set("2026-12-24T06:00:00.000000Z")
    capsys.readouterr()
    line = f"{file.name}:1:2026-12-24:0.00005"
    assert human.run(*_spend("0.0001", "0.0001", line)) == 0
    assert capsys.readouterr().out.count("WARNING: opening spend") == (2 if warned else 0)


def test_earlier_opening_spend_of_the_month_does_not_hold_a_cost_for_the_day(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(path, NEWER, UnrecordedCost("missing", 10, TODAY))
    for _ in range(2):
        assert human.run(*_spend("0.00001", "0")) == 0
        output = capsys.readouterr().out
        assert "WARNING: opening spend for the day would be 0.000000 in all" in output
        assert "WARNING: opening spend for the month" not in output


def test_each_period_warns_only_once(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*_spend("0", "0")) == 0
    later = "main.db.archive-20261224T050000000000Z"
    _archive(path, later, UnrecordedCost("missing", 10, "2026-12-24T04:00:00.000000Z"))
    human.clock.set("2026-12-24T06:00:00.000000Z")
    capsys.readouterr()
    assert human.run(*_spend("0", "0")) == 0
    assert capsys.readouterr().out.count("WARNING: opening spend") == 2


def test_a_damaged_line_of_a_call_that_the_ledger_has_is_stated_as_0(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 9)
        writer.stop("test")
    file = _archive(path, NEWER)
    file.write_bytes(b"cut off\n")
    settle = ("settle", "main", "--call", "a", "--amount-usd", "0.000005", "--reason", "checked")
    assert human.run(*settle) == 0
    capsys.readouterr()
    assert human.run(*_spend("0.000005", "0.000005", f"{file.name}:1:2026-12-24:0")) == 0
    output = capsys.readouterr().out
    assert "WARNING: opening spend" not in output
    assert "stated as 0.000000 on 2026-12-24" in output
    assert "The ledger lacks" not in output
    assert spending(path, human.clock) == (0, 0)  # The settlement counts the call.


def test_a_cost_from_a_fast_clock_whose_call_the_ledger_has_is_shown_apart(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("known", 9)
    early = "main.db.archive-20261224T000000000000Z"  # Before START, when both were reserved.
    _archive(path, early, UnrecordedCost("known", 5, START), UnrecordedCost("lost", 5, START))
    assert refused(human, "opening-spend", "main")
    shown = capsys.readouterr().out.partition("Archived costs from a clock")[2]
    [lost, known] = shown.split("Archived costs from a clock")
    assert "with other-cost:\n" in lost
    assert "call 'lost'" in lost
    assert "call 'known'" not in lost
    assert "enter nothing else for them:\n" in known
    assert "call 'known'" in known
    assert "call 'lost'" not in known


def test_opening_spend_of_another_day_or_month_does_not_hold_an_archived_cost(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*_spend("0.00001", "0.00001")) == 0
    for time, name, warned in (
        ("2026-12-25T00:00:00.000000Z", "main.db.archive-20261225T000000000000Z", ["day"]),
        ("2027-01-01T00:00:00.000000Z", "main.db.archive-20270101T000000000000Z", ["month", "day"]),
    ):
        human.clock.set(time)
        _archive(path, name, UnrecordedCost("a", 10, time))
        capsys.readouterr()
        assert human.run(*_spend("0", "0")) == 0
        output = capsys.readouterr().out
        for period in ("month", "day"):
            warning = f"WARNING: opening spend for the {period} would be 0.000000 in all"
            assert (warning in output) is (period in warned)


def test_an_earlier_month_shows_what_was_already_entered_for_it(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(path, NEWER, UnrecordedCost("a", 5, START), UnrecordedCost("b", 5, NOVEMBER))
    assert human.run(*_spend("0.000005", "0.000005")) == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(9, ["2026-11", "2026-12", "2027-01"], reason="spread")
        writer.other_cost(4, ["2026-10"], reason="other month")
    human.clock.set("2027-01-02T00:00:00.000000Z")
    capsys.readouterr()
    assert refused(human, "opening-spend", "main")
    shown = capsys.readouterr().out.splitlines()
    entered = "  Already entered for this month, so do not enter these again:"
    spread = "    entry 5: other_cost, because 'spread': 0.000003"
    november = shown.index("Archived costs of 2026-11, 0.000005 in total:")
    assert shown[november + 2 : november + 4] == [entered, spread]
    december = shown.index("Archived costs of 2026-12, 0.000005 in total:")
    assert shown[december + 2 : december + 5] == [
        entered,
        "    entry 4: opening_spend: 0.000005",
        spread,
    ]
    assert "other month" not in "".join(shown)


@pytest.mark.parametrize(
    ("archive", "reserved_at"),
    [
        (NEWER, "2026-12-25T00:00:00.000000Z"),  # Tomorrow.
        ("main.db.archive-20270101T000000000000Z", "2026-12-25T00:00:00.000000Z"),
        ("main.db.archive-20261224T000000000000Z", START),  # After it was archived.
    ],
)
def test_a_cost_from_a_clock_that_ran_ahead_is_shown_apart(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], archive: str, reserved_at: str
) -> None:
    _archive(path, archive, UnrecordedCost("a", 5, reserved_at))
    assert human.run(*_spend("0", "0")) == 0
    output = capsys.readouterr().out
    assert "other-cost:\n  main.db.archive" in output.partition("a clock that ran ahead")[2]
    assert "Archived costs of" not in output
    assert "WARNING" not in output


def test_open_calls_of_earlier_months_have_their_own_warning(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("old", 9)
    human.clock.set("2027-01-02T00:00:00.000000Z")
    assert refused(human, "opening-spend", "main")
    output = capsys.readouterr().out
    assert "count it twice:\nOpen call 'old', reserved at" in output
    assert "count as their reservations" not in output
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("new", 9)
    assert refused(human, "opening-spend", "main")
    assert capsys.readouterr().out.count("Open call 'new'") == 1


# Damaged lines


def test_a_damaged_line_that_an_entry_handled_needs_no_statement(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 9)
    unrecorded_path(path).write_bytes(b"cut off\n")
    settle = ("settle", "main", "--line", "1", "--call", "a", "--amount-usd", "0.000005")
    assert human.run(*settle, "--reason", "checked") == 0
    assert human.run("replace", "main") == 1  # Shows the time of the latest entry as START.
    assert human.run("backup", "main") == 0
    source = next(path.parent.glob("*.backup-*")).name
    assert human.run("restore", "main", "--source", source, "--reason", "test") == 0
    capsys.readouterr()
    assert human.run(*_spend("0", "0")) == 0
    assert "Entry 9 of this ledger handles the line" in capsys.readouterr().out
    statement = f"{NEWER}.unrecorded:1:2026-12-24:0.000005"
    assert refused(human, *_spend("0", "0", statement))
    assert "not damaged archived lines that need a statement" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("archive", "later_call"),
    [(NEWER, True), ("main.db.archive-20261224T000000000000Z", False)],
)
def test_an_entry_before_a_later_call_or_after_the_archive_handled_a_line_of_another_file(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], archive: str, later_call: bool
) -> None:
    open_for_calls(path, human.clock)
    line = UnrecordedLine("main.db.unrecorded", 1, hashlib.sha256(b"cut off").hexdigest())
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 9)
        writer.settle("a", 5, line=line)
        if later_call:
            writer.reserve("b", 9)
        writer.stop("test")
    _archive(path, archive).write_bytes(b"cut off\n")
    assert refused(human, *_spend("0", "0"))
    assert "handles the line" not in capsys.readouterr().out


def test_a_damaged_line_must_be_stated_by_its_file_and_number(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    file = _archive(path, NEWER, UnrecordedCost("b", 10, YESTERDAY))
    with file.open("ab") as lines:
        lines.write(b"cut\x1b[2J\noff\n")
    assert refused(human, *_spend("1", "1"))
    [output, error] = capsys.readouterr()
    assert "Damaged archived lines, with an unknown day or cost:" in output
    assert f"  {file.name}:2: starts with b'cut\\x1b[2J', SHA-256" in output
    assert "New opening spend" not in output
    assert "if this ledger has the call, correct it with settle and state 0 as the cost" in error
    assert error.endswith(f" twice: {file.name}:2, {file.name}:3\n")

    second, third = f"{file.name}:2:2026-12-24:0.0003", f"{file.name}:3:2026-12-01:0.004"
    assert refused(human, *_spend("1", "1", second))
    assert capsys.readouterr().err.endswith(f" twice: {file.name}:3\n")
    assert human.run(*_spend("0.00431", "0.000299", second, third)) == 0
    output = capsys.readouterr().out
    assert "Archived costs of 2026-12, 0.004310 in total:" in output
    assert "stated as 0.000300 on 2026-12-24" in output
    assert "The ledger lacks 0.004310 of these for this month and 0.000300 for today." in output
    assert "Damaged archived lines" not in output
    assert "WARNING: opening spend for the day" in output
    assert "WARNING: opening spend for the month" not in output


def test_a_damaged_line_of_an_earlier_month_is_only_shown(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in (OLDER, "main.db.archive-20251224T000000000000Z"):
        _archive(path, name).write_bytes(b"cut off\n")
    assert human.run(*_spend("0", "0")) == 0
    output = capsys.readouterr().out
    assert output.count(".unrecorded:1: starts with b'cut off'") == 2
    assert "for earlier months with other-cost" in output


def test_a_damaged_line_of_an_earlier_month_can_still_be_stated(path: Path, human: Human) -> None:
    file = _archive(path, OLDER)
    file.write_bytes(b"cut off\n")
    assert human.run(*_spend("0", "0", f"{file.name}:1:2026-11-30:0.01")) == 0


@pytest.mark.parametrize("name", ["main.db.archive-old", "main.db.archive-20270101T000000000000Z"])
def test_a_damaged_line_archived_at_an_unknown_or_later_time_must_be_stated(
    path: Path, human: Human, name: str
) -> None:
    _archive(path, name).write_bytes(b"cut off\n")
    assert refused(human, *_spend("0", "0"))


def test_an_intact_line_without_a_valid_time_must_be_stated(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    file = _archive(path, NEWER, UnrecordedCost("a", 5, "\x1b[2J"))
    assert refused(human, *_spend("0", "0"))
    assert "reserved at '\\x1b[2J'" in capsys.readouterr().out
    assert human.run(*_spend("0.000005", "0", f"{file.name}:1:2026-12-23:0.000005")) == 0


@pytest.mark.parametrize(
    ("lines", "error"),
    [
        (["{file}:1:2026-12-24:1"], "lines that need a statement: {file}:1"),
        (["{file}:3:2026-12-24:1"], "lines that need a statement: {file}:3"),
        (["other:2:2026-12-24:1"], "lines that need a statement: other:2"),
        (["{file}:2:2026-12-24:1", "{file}:2:2026-12-23:1"], "a line more than once"),
        (["{file}:2:2026-12-25:1"], "a day that has not begun"),
    ],
)
def test_a_stated_line_that_does_not_fit_is_refused(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], lines: list[str], error: str
) -> None:
    file = _archive(path, NEWER, UnrecordedCost("b", 10, YESTERDAY))
    with file.open("ab") as damaged:
        damaged.write(b"cut off\n")
    assert refused(human, *_spend("2", "2", *(line.format(file=file.name) for line in lines)))
    assert error.format(file=file.name) in capsys.readouterr().err


def test_an_archived_file_that_changes_at_the_prompt_refuses_the_entry(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(path, NEWER)
    human.at_prompt = lambda: _archive(path, NEWER, UnrecordedCost("b", 10, YESTERDAY))
    before = path.read_bytes()
    assert human.run(*_spend("0", "0")) == 1
    assert "has changed" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_an_archived_file_that_cannot_be_read_refuses_the_entry(path: Path, human: Human) -> None:
    unrecorded_path(path.with_name(NEWER)).mkdir()
    assert human.run(*_spend("0", "0")) == 1
    assert human.prompts == 0
