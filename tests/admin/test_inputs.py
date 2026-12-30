"""Amounts, reasons, and options as a human types them."""

import argparse

import pytest

from freelunch.admin.inputs import (
    micro_usd,
    month,
    months_through,
    number,
    parser,
    usd,
    written_text,
)


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("0", 0),
        ("0.000001", 1),
        ("12.34", 12_340_000),
        ("007.5", 7_500_000),
        ("0.123456", 123_456),
        ("999999.999999", 999_999_999_999),
        ("1000000", 1_000_000_000_000),
        ("1000000.000000", 1_000_000_000_000),
    ],
)
def test_an_amount_is_converted_exactly(text: str, amount: int) -> None:
    assert micro_usd(text) == amount


@pytest.mark.parametrize(
    "text",
    ["", " 1", "1 ", "1\n", "+1", "-1", ".5", "1.", "1.0000001", "1,000", "1e3", "NaN", "$1", "１"],
)
def test_text_outside_the_pattern_is_not_an_amount(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="is not an amount"):
        micro_usd(text)


@pytest.mark.parametrize("text", ["1000000.000001", "1000001", "9" * 5000])
def test_an_amount_above_the_maximum_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="above the maximum"):
        micro_usd(text)


@pytest.mark.parametrize(
    ("amount", "text"),
    [(0, "0.000000"), (1, "0.000001"), (12_340_000, "12.340000"), (-1_500_000, "-1.500000")],
)
def test_amounts_are_shown_with_every_micro_usd(amount: int, text: str) -> None:
    assert usd(amount) == text


@pytest.mark.parametrize("text", ["", "  ", "\t\n", "\u3000"])
def test_blank_text_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="blank"):
        written_text(text)


def test_text_is_kept_and_what_cannot_be_stored_is_escaped() -> None:
    assert written_text("太貴了") == "太貴了"
    assert written_text("bad" + chr(0xDCFF)) == "bad\\udcff"


@pytest.mark.parametrize("text", ["2026-01", "2026-12"])
def test_a_month_is_kept(text: str) -> None:
    assert month(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "2026-00",
        "2026-13",
        "2026-1",
        "26-12",
        "2026-12-24",
        "2026-12\n",
    ],
)
def test_text_that_is_not_a_month_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="is not a UTC month"):
        month(text)


@pytest.mark.parametrize(
    ("first", "last", "months"),
    [
        ("2026-12", "2026-12", ["2026-12"]),
        ("2026-11", "2027-02", ["2026-11", "2026-12", "2027-01", "2027-02"]),
        ("2026-12", "2026-11", []),
    ],
)
def test_months_run_across_a_year(first: str, last: str, months: list[str]) -> None:
    assert months_through(first, last) == months


def test_the_number_of_an_entry_or_line_is_a_whole_number_above_zero() -> None:
    assert number("12") == 12
    for text in ("0", "-1", "1.0", "01", "", "²", "9" * 19):
        with pytest.raises(argparse.ArgumentTypeError, match="is not a number from 1"):
            number(text)


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["stop"],
        ["unknown", "main"],
        ["create", "main", "--mark", "live"],
        ["stop", "main", "--rea", "an abbreviated option"],
        ["opening-spend", "main", "--month-total-usd", "-1", "--day-total-usd", "0"],
        ["other-cost", "main", "--amount-usd", "-1"],
        ["other-cost", "main", "--month", "2026-13"],
        ["other-cost", "main", "--through", "2026-1"],
        ["other-cost", "main", "--reason", " "],
        ["other-cost", "main", "--conversion", " "],
        ["income", "main", "--month", "2026-13"],
        ["refund", "main", "--original", "0"],
        ["settle", "main", "--line", "0"],
        ["replace", "main", "--mark", "live"],
        ["restore", "main", "--reason", " "],
        ["opening-spend", "main", "--archived-line", "file:1:2026-12-24"],
        ["opening-spend", "main", "--archived-line", "file:0:2026-12-24:1"],
        ["opening-spend", "main", "--archived-line", "file:1:2026-02-30:1"],
        ["opening-spend", "main", "--archived-line", "file:1:20261224:1"],
        ["opening-spend", "main", "--archived-line", "file:1:2026-12-24:-1"],
        ["opening-spend", "main", "--archived-line", "file:1:2026-12-24:1:2"],
    ],
)
def test_an_invalid_command_line_is_refused(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        parser().parse_args(arguments)
    assert error.value.code == 2
    assert "usage:" in capsys.readouterr().err
