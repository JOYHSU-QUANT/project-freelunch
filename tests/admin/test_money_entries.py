"""Costs, income, refunds, credit purchases, and corrections that a human enters."""

from pathlib import Path

import pytest

from freelunch.ledger import Entry, Kind, open_ledger
from tests.admin.conftest import Human, refused
from tests.conftest import START
from tests.ledger.conftest import entries

WHY = ("--reason", "hosting")
WHOLE = ("--month", "2026-10", "--through", "2026-12")


@pytest.fixture
def cost(path: Path, human: Human) -> int:
    """The number of a cost of 100 micro-USD over three months, which store 34, 33, and 33."""
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        return writer.other_cost(100, ["2026-10", "2026-11", "2026-12"], reason="domain")


def _months(path: Path, human: Human) -> dict[str, int]:
    """What the latest entry stores for each month."""
    with open_ledger(path, human.clock, read_only=True) as ledger:
        return ledger.months(len(ledger.entries()))


def test_a_cost_counts_in_the_month_it_was_paid(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ("other-cost", "main", "--amount-usd", "12.34", "--month", "2026-11", *WHY)
    assert human.run(*arguments) == 0
    assert entries(path, human.clock)[-1] == Entry(
        4, Kind.OTHER_COST, START, amount_micro_usd=12_340_000, reason="hosting"
    )
    assert _months(path, human) == {"2026-11": 12_340_000}
    output = capsys.readouterr().out
    assert "New other cost: 12.340000, because 'hosting'" in output
    assert "Conversion: none, so it was paid in USD" in output


def test_a_cost_for_several_months_is_spread_over_them(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    months = ("--month", "2026-12", "--through", "2027-02")
    arguments = ("other-cost", "main", "--amount-usd", "0.0001", *months, *WHY)
    assert human.run(*arguments, "--conversion", "ECB") == 0
    assert entries(path, human.clock)[-1].conversion == "ECB"
    assert _months(path, human) == {"2026-12": 34, "2027-01": 33, "2027-02": 33}
    lines = capsys.readouterr().out.splitlines()
    assert ["  2026-12: 0.000034", "  2027-01: 0.000033", "  2027-02: 0.000033"] == [
        line for line in lines if line.startswith("  ")
    ]


def test_months_in_the_wrong_order_are_refused(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    months = ("--month", "2026-12", "--through", "2026-11")
    assert refused(human, "other-cost", "main", "--amount-usd", "1", *months, *WHY)
    assert "2026-11 is before 2026-12" in capsys.readouterr().err


def test_a_cost_of_only_a_later_month_is_refused(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(human, "other-cost", "main", "--amount-usd", "1", "--month", "2027-01", *WHY)
    assert "paid in 2027-01 yet" in capsys.readouterr().err


def test_income_counts_in_the_month_it_was_received(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    conversion = "EUR 90 at 1.1 on 2026-11-02, ECB"
    arguments = ("income", "main", "--amount-usd", "99", "--month", "2026-11", *WHY)
    assert human.run(*arguments, "--conversion", conversion) == 0
    assert entries(path, human.clock)[-1] == Entry(
        *(4, Kind.INCOME, START),
        amount_micro_usd=99_000_000,
        reason="hosting",
        conversion=conversion,
    )
    assert _months(path, human) == {"2026-11": 99_000_000}
    output = capsys.readouterr().out
    assert f"Conversion: {conversion!r}" in output
    assert "  2026-11: 99.000000" in output


def test_income_from_a_later_month_is_refused(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(human, "income", "main", "--amount-usd", "1", "--month", "2027-01", *WHY)
    assert "in 2027-01 yet" in capsys.readouterr().err


def test_a_credit_purchase_counts_in_no_month(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ("credit-purchase", "main", "--amount-usd", "10", *WHY, "--conversion", "ECB")
    assert human.run(*arguments) == 0
    assert entries(path, human.clock)[-1] == Entry(
        *(4, Kind.CREDIT_PURCHASE, START),
        amount_micro_usd=10_000_000,
        reason="hosting",
        conversion="ECB",
    )
    assert _months(path, human) == {}
    assert "Record its fee with other-cost" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        ("other-cost", "main", "--month", "2026-12"),
        ("income", "main", "--month", "2026-12"),
        ("credit-purchase", "main"),
        ("refund", "main", "--original", "4", *WHOLE),
    ],
)
def test_an_amount_of_zero_is_refused(
    cost: int, human: Human, capsys: pytest.CaptureFixture[str], arguments: tuple[str, ...]
) -> None:
    assert refused(human, *arguments, "--amount-usd", "0", *WHY)
    assert "must be above zero" in capsys.readouterr().err


# Refunds


def _refund(cost: int, amount: str, *more: str, months: tuple[str, ...] = WHOLE) -> tuple[str, ...]:
    original = ("--original", str(cost))
    return ("refund", "main", *original, "--amount-usd", amount, *WHY, *months, *more)


def test_a_refund_counts_in_the_months_of_its_original(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    assert human.run(*_refund(cost, "0.00005", "--conversion", "ECB")) == 0
    assert entries(path, human.clock)[-1] == Entry(
        *(5, Kind.REFUND, START),
        amount_micro_usd=50,
        original_id=cost,
        reason="hosting",
        conversion="ECB",
    )
    assert _months(path, human) == {"2026-10": 18, "2026-11": 16, "2026-12": 16}
    output = capsys.readouterr().out
    assert "Entry 4: other_cost on 2026-12-24, because 'domain': 0.000100" in output
    assert "New refund of entry 4: 0.000050, because 'hosting'" in output
    assert "  2026-10: 0.000018" in output
    assert "WARNING" not in output


@pytest.mark.parametrize(
    ("months", "stored"),
    [
        (("--month", "2026-11"), {"2026-11": 50}),
        (("--month", "2026-11", "--through", "2026-12"), {"2026-11": 25, "2026-12": 25}),
    ],
)
def test_a_refund_for_part_of_the_period_counts_only_there(
    path: Path, human: Human, cost: int, months: tuple[str, ...], stored: dict[str, int]
) -> None:
    assert human.run(*_refund(cost, "0.00005", months=months)) == 0
    assert _months(path, human) == stored


@pytest.mark.parametrize(
    ("months", "error"),
    [
        (("--month", "2026-09"), "must be months the original counts in"),
        (("--month", "2026-12", "--through", "2027-01"), "must be months the original counts in"),
        (("--month", "2026-12", "--through", "2026-11"), "2026-11 is before 2026-12"),
        ((), "all of them are --month 2026-10 --through 2026-12"),
        (("--through", "2026-12"), "--through needs --month"),
    ],
)
def test_a_refund_for_other_months_is_refused(
    human: Human, capsys: pytest.CaptureFixture[str], cost: int, months: tuple[str, ...], error: str
) -> None:
    assert refused(human, *_refund(cost, "0.00005", months=months))
    assert error in capsys.readouterr().err


def test_only_refunds_above_the_corrected_original_are_warned_about_before_the_prompt(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.correct(cost, 90)
        writer.correct(writer.refund(cost, 10, reason="part"), 30)
    seen: list[str] = []
    human.at_prompt = lambda: seen.append(capsys.readouterr().out)
    assert human.run(*_refund(cost, "0.00006")) == 0
    assert human.run(*_refund(cost, "0.000001")) == 0
    [exact, above] = seen
    earlier = "Entry 6: refund on 2026-12-24, of entry 4, because 'part': 0.000030"
    assert f"Earlier refund: {earlier}" in exact
    assert "WARNING" not in exact
    assert "WARNING: the refunds total 0.000091, above the original 0.000090" in above


@pytest.mark.parametrize(
    ("refunds", "amount", "months", "warning"),
    [
        ([], "0.000035", ("--month", "2026-10"), None),  # One micro-USD can come from rounding.
        ([], "0.000036", ("--month", "2026-10"), "for 2026-10 are 0.000036, above its 0.000034"),
        ([50], "0.00005", WHOLE, None),  # The halves store 18 and 18 of the 34 in 2026-10.
        ([50], "0.00002", ("--month", "2026-12"), "for 2026-12 are 0.000036, above its 0.000033"),
    ],
)
def test_refunds_above_one_month_of_the_original_are_warned_about(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    cost: int,
    refunds: list[int],
    amount: str,
    months: tuple[str, ...],
    warning: str | None,
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        for micro_usd in refunds:
            writer.refund(cost, micro_usd)
    assert human.run(*_refund(cost, amount, months=months)) == 0
    warnings = [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]
    assert warnings == ([f"WARNING: the refunds {warning}"] if warning else [])


def test_a_correction_that_leaves_one_month_below_its_refund_warns(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.refund(cost, 30, months=["2026-10"])
    assert human.run(*_correct(cost, "0.00006")) == 0
    expected = "WARNING: the refunds for 2026-10 are 0.000030, above its 0.000020"
    assert expected in capsys.readouterr().out


def test_a_refund_written_while_the_human_reads_refuses_another(
    path: Path, human: Human, cost: int
) -> None:
    def refund() -> None:
        with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
            writer.refund(cost, 100)

    human.at_prompt = refund
    assert human.run(*_refund(cost, "0.0001")) == 1
    assert len(entries(path, human.clock)) == 5


def test_a_converted_original_is_shown_with_its_conversion(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        income = writer.income(100, "2026-12", conversion="EUR 90, ECB")
    assert human.run(*_refund(income, "0.00005", months=())) == 0
    assert _months(path, human) == {"2026-12": 50}
    output = capsys.readouterr().out
    assert "Entry 4: income on 2026-12-24, converted from 'EUR 90, ECB': 0.000100" in output
    assert "Conversion: none, although the original has one" in output


# Corrections


def _correct(original: int, amount: str, *more: str) -> tuple[str, ...]:
    return ("correct", "main", "--original", str(original), "--amount-usd", amount, *WHY, *more)


def test_a_correction_stores_the_difference_from_all_earlier_ones(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    assert human.run(*_correct(cost, "0.000098")) == 0
    capsys.readouterr()
    assert human.run(*_correct(cost, "0.000101", "--conversion", "ECB")) == 0
    assert entries(path, human.clock)[-1] == Entry(
        *(6, Kind.CORRECTION, START),
        amount_micro_usd=3,
        original_id=cost,
        reason="hosting",
        conversion="ECB",
    )
    assert _months(path, human) == {"2026-10": 1, "2026-11": 1, "2026-12": 1}
    output = capsys.readouterr().out
    assert "because 'domain': 0.000098" in output
    assert "New correction of entry 4: 0.000003, which makes it 0.000101, because" in output
    assert "  2026-10: 0.000001" in output
    assert "New block" not in output


def test_an_entry_can_be_corrected_to_zero(path: Path, human: Human, cost: int) -> None:
    assert human.run(*_correct(cost, "0")) == 0
    assert _months(path, human) == {"2026-10": -34, "2026-11": -33, "2026-12": -33}


def test_the_correction_of_a_converted_amount_needs_a_conversion_unless_it_is_zero(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        income = writer.income(100, "2026-12", conversion="EUR 90, ECB")
    assert refused(human, *_correct(income, "0.00005"))
    assert "needs --conversion" in capsys.readouterr().err
    assert human.run(*_correct(income, "0.00005", "--conversion", "EUR 45, ECB")) == 0
    assert entries(path, human.clock)[-1].conversion == "EUR 45, ECB"
    assert human.run(*_correct(income, "0")) == 0


def test_a_corrected_conversion_replaces_the_original_one(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.correct(cost, 90, conversion="EUR 80, ECB")
        writer.correct(cost, 70, conversion="EUR 60, ECB")
        writer.correct(cost, 0)
    human.run("refund", "main")
    assert "converted from 'EUR 60, ECB': 0.000000" in capsys.readouterr().out
    assert refused(human, *_correct(cost, "0.00005"))
    assert "needs --conversion" in capsys.readouterr().err
    assert human.run(*_refund(cost, "0.00001")) == 0
    assert "although the original has one" in capsys.readouterr().out


def test_a_correction_that_changes_nothing_is_refused(
    human: Human, capsys: pytest.CaptureFixture[str], cost: int
) -> None:
    assert refused(human, *_correct(cost, "0.0001"))
    assert "entry 4 already counts as 0.000100" in capsys.readouterr().err


@pytest.mark.parametrize(("amount", "blocks"), [("0.0001", False), ("0.000101", True)])
def test_a_settlement_corrected_above_its_reservation_shows_and_adds_a_block(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], amount: str, blocks: bool
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("other", 1)
        writer.reserve("a", 100)
        settlement = writer.settle("a", 50)
    assert human.run(*_correct(settlement, amount)) == 0
    output = capsys.readouterr().out
    assert "Entry 6: settlement on 2026-12-24, for call 'a': 0.000050" in output
    shown = "New block: call 'a' would cost 0.000101 with 0.000100 reserved"
    assert (shown in output) is blocks
    assert output.count("New block") == blocks
    kinds = [entry.kind for entry in entries(path, human.clock)[6:]]
    assert kinds == [Kind.CORRECTION, Kind.BLOCK][: 1 + blocks]


@pytest.mark.parametrize(
    ("corrected", "amount", "warned"),
    [("cost", "0.000029", True), ("cost", "0.00003", False), ("refund", "0.000101", True)],
)
def test_a_correction_that_leaves_refunds_above_their_original_warns(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    cost: int,
    corrected: str,
    amount: str,
    warned: bool,
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        refund = writer.refund(cost, 30)
    assert human.run(*_correct({"cost": cost, "refund": refund}[corrected], amount)) == 0
    assert ("WARNING: the refunds total" in capsys.readouterr().out) is warned


# Choosing the original


@pytest.mark.parametrize(("command", "listed"), [("refund", [4, 7, 8]), ("correct", [4, 5, 7, 8])])
def test_without_an_original_the_entries_to_choose_from_are_listed(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    cost: int,
    command: str,
    listed: list[int],
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.refund(cost, 30)
        writer.reserve("a", 100)
        writer.settle("a", 50)
        writer.income(5, "2026-12")
        writer.correct(cost, 90)
    assert human.run(command, "main") == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("Entry ")]
    assert [int(line.split(":")[0].removeprefix("Entry ")) for line in lines] == listed
    assert lines[0] == "Entry 4: other_cost on 2026-12-24, because 'domain': 0.000090"


@pytest.mark.parametrize("command", ["refund", "correct"])
def test_a_ledger_with_nothing_to_choose_from_says_so(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    assert human.run(command, "main") == 1
    assert "No entries to choose from" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["refund", "correct"])
def test_an_original_without_an_amount_is_shown(
    human: Human, capsys: pytest.CaptureFixture[str], cost: int, command: str
) -> None:
    assert refused(human, command, "main", "--original", str(cost))
    [output, error] = capsys.readouterr()
    assert "because 'domain': 0.000100" in output
    assert "  2026-10: 0.000034" in output
    assert "needs --original and --amount-usd and --reason" in error


@pytest.mark.parametrize(
    ("command", "original", "error"),
    [
        ("refund", 2, "entry 2 is a stop entry, which cannot be refunded"),
        ("refund", 5, "entry 5 is a refund entry, which cannot be refunded"),
        ("refund", 6, "there is no entry 6"),
        ("correct", 2, "entry 2 is a stop entry, which cannot be corrected"),
        ("correct", 6, "there is no entry 6"),
    ],
)
def test_an_original_of_the_wrong_kind_is_refused(
    path: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    cost: int,
    command: str,
    original: int,
    error: str,
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.refund(cost, 30)
    assert refused(human, command, "main", "--original", str(original), "--amount-usd", "1", *WHY)
    assert error in capsys.readouterr().err


def test_a_refund_of_an_original_over_two_months_must_name_them(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        cost = writer.other_cost(100, ["2026-11", "2026-12"])
    assert refused(human, *_refund(cost, "0.00005", months=()))
    assert "all of them are --month 2026-11 --through 2026-12" in capsys.readouterr().err
