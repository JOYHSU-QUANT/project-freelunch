"""Splits preserve the total and follow the months' weights."""

import pytest

from freelunch.ledger import RejectedEntryError
from freelunch.ledger.money import check_micro_usd, split


@pytest.mark.parametrize(
    ("total", "weights", "shares"),
    [
        (100, {"2026-01": 1, "2026-02": 1, "2026-03": 1}, [34, 33, 33]),
        (101, {"2026-01": 1, "2026-02": 1, "2026-03": 1}, [34, 34, 33]),
        (2, {"2026-01": 1, "2026-02": 1, "2026-03": 1}, [1, 1, 0]),
        (50, {"2026-01": 34, "2026-02": 33, "2026-03": 33}, [18, 16, 16]),
        (10, {"2026-01": 0, "2026-02": 1, "2026-03": 2}, [0, 4, 6]),
        (0, {"2026-01": 1, "2026-02": 2}, [0, 0]),
        (5, {"2026-01": 0, "2026-02": 0}, [3, 2]),
    ],
)
def test_split_preserves_the_total_and_gives_leftovers_to_the_earliest_months(
    total: int, weights: dict[str, int], shares: list[int]
) -> None:
    result = split(total, weights)
    assert list(result.values()) == shares
    assert sum(shares) == total


def test_split_orders_the_months_itself() -> None:
    assert split(3, {"2027-01": 1, "2026-12": 1}) == {"2026-12": 2, "2027-01": 1}


@pytest.mark.parametrize("amount", [2**63 - 1, 1 - 2**63])
def test_the_largest_amounts_sqlite_can_store_are_accepted(amount: int) -> None:
    check_micro_usd(amount)


@pytest.mark.parametrize("amount", [2**63, -(2**63)])
def test_an_amount_too_large_to_store_is_rejected(amount: int) -> None:
    with pytest.raises(RejectedEntryError, match="too large"):
        check_micro_usd(amount)


def test_an_amount_without_a_month_gets_no_shares() -> None:
    assert split(5, {}) == {}
