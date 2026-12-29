"""The most a call can cost, and which reported costs count."""

from decimal import ROUND_DOWN, Context, Decimal, localcontext

import pytest

from freelunch.budget.prices import (
    APPROVED,
    CHEAPEST_CALL_MICRO_USD,
    reported_cost,
    round_up,
    worst_case,
)


def test_every_approved_model_has_a_price_above_zero() -> None:
    assert set(APPROVED) == {"fake/small", "fake/large"}
    for price in APPROVED.values():
        assert price.input_usd > 0
        assert price.output_usd > 0


def test_the_worst_case_counts_all_input_and_output_tokens() -> None:
    assert worst_case(["fake/small"], "", 1) == 100 + 5
    assert worst_case(["fake/small"], "abc", 1) == 103 + 5
    assert worst_case(["fake/small"], "", 10) == 100 + 50


def test_the_worst_case_ignores_other_decimal_settings() -> None:
    with localcontext(Context(prec=1, rounding=ROUND_DOWN)):
        assert worst_case(["fake/small"], "x" * 90, 1) == 195


def test_input_counts_one_token_for_every_byte_of_text() -> None:
    assert worst_case(["fake/small"], "免費", 1) == 100 + 6 + 5


@pytest.mark.parametrize("models", [["fake/small", "fake/large"], ["fake/large", "fake/small"]])
def test_the_worst_case_uses_the_most_expensive_model(models: list[str]) -> None:
    assert worst_case(models, "", 1) == 1000 + 50


def test_the_cheapest_call_is_the_smallest_request_to_the_cheapest_model() -> None:
    assert CHEAPEST_CALL_MICRO_USD == 100 + 5


@pytest.mark.parametrize(
    ("usd", "micro_usd"),
    [
        ("0.000001", 1),
        ("0.0000010000000000000000000000000000000000001", 2),
        ("1e-9999", 1),
        ("0.0000019", 2),
        ("12.34", 12_340_000),
    ],
)
def test_amounts_are_rounded_up(usd: str, micro_usd: int) -> None:
    assert round_up(Decimal(usd)) == micro_usd


def test_an_enormous_amount_stays_too_large_for_a_ledger() -> None:
    assert round_up(Decimal("1e999999")) == 2**63 * 1_000_000


@pytest.mark.parametrize(("cost", "micro_usd"), [(Decimal("0.0000001"), 1), (2, 2_000_000)])
def test_a_positive_number_is_a_usable_cost(cost: object, micro_usd: int) -> None:
    assert reported_cost(cost) == micro_usd


@pytest.mark.parametrize(
    "cost",
    [
        None,
        "0.01",
        0.01,
        True,
        False,
        0,
        -1,
        Decimal(0),
        Decimal("-0.01"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
def test_any_other_cost_is_unusable(cost: object) -> None:
    assert reported_cost(cost) is None
