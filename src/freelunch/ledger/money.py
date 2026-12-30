"""Splitting integer micro-USD over months without losing any."""

from collections.abc import Iterable, Mapping

from freelunch.ledger.errors import RejectedEntryError

MAX_MICRO_USD = 2**63 - 1  # The largest integer SQLite can store.


def check_micro_usd(amount: int) -> None:
    """Reject what SQLite would quietly store as an integer, such as `1.0` or `True`."""
    if type(amount) is not int:
        raise TypeError(f"micro-USD amounts are integers, not {type(amount).__name__}")
    if abs(amount) > MAX_MICRO_USD:
        raise RejectedEntryError("the amount is too large to store")


def split(total: int, weights: Mapping[str, int]) -> dict[str, int]:
    """Split `total` over the months in proportion to their weights, preserving the total.

    Months weigh the same if none has a weight. Leftover micro-USD go to the earliest months
    that have one. Without any month the result is empty, which the database rejects.
    """
    if not any(weights.values()):
        weights = dict.fromkeys(weights, 1)
    months = sorted(weights)
    whole = sum(weights.values())
    shares = {month: total * weights[month] // whole for month in months}
    leftover = total - sum(shares.values())
    for month in [month for month in months if weights[month]][:leftover]:
        shares[month] += 1
    return shares


def split_evenly(total: int, months: Iterable[str]) -> dict[str, int]:
    return split(total, dict.fromkeys(months, 1))
