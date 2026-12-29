"""The approved models, their list prices, and turning US dollars into micro-USD."""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, Context, Decimal, localcontext
from types import MappingProxyType

# Room for what a provider adds around the prompt, such as role markers.
EXTRA_INPUT_TOKENS = 100

_MOST_USD = Decimal(2**63)  # A million times what a ledger can store.
_MOST_TOKENS = 2**63  # Far above the limit of one call, and still quick to multiply.
_ROUND_UP = Context(prec=100, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class Price:
    """What a model charges per token. The approved models charge for nothing else."""

    input_usd: Decimal
    output_usd: Decimal


APPROVED: Mapping[str, Price] = MappingProxyType(
    {
        "fake/small": Price(Decimal("0.000001"), Decimal("0.000005")),
        "fake/large": Price(Decimal("0.000010"), Decimal("0.000050")),
    }
)


def round_up(usd: Decimal) -> int:
    """Whole micro-USD, never less than the amount.

    An amount too large for any ledger stays too large but becomes short enough to handle, since
    a provider could report one with a million digits.
    """
    return math.ceil(_ROUND_UP.scaleb(min(usd, _MOST_USD), 6))


def worst_case(models: Iterable[str], prompt: str, max_output_tokens: int) -> int:
    """The most a request can cost in micro-USD, whichever of the approved models answers."""
    # A token is never less than one byte of text, so there are at most this many.
    input_tokens = len(prompt.encode()) + EXTRA_INPUT_TOKENS
    output_tokens = min(max_output_tokens, _MOST_TOKENS)
    prices = [APPROVED[model] for model in models]
    with localcontext(_ROUND_UP):  # So no other code's decimal settings can lower it.
        return round_up(
            max(
                input_tokens * price.input_usd + output_tokens * price.output_usd
                for price in prices
            )
        )


# No request can reserve less than this.
CHEAPEST_CALL_MICRO_USD = min(worst_case([model], "", 1) for model in APPROVED)


def reported_cost(cost_usd: object) -> int | None:
    """What a provider's reported cost is in micro-USD, or None if it cannot be right.

    Zero cannot be right, because every approved model has a price.
    """
    if isinstance(cost_usd, bool) or not isinstance(cost_usd, int | Decimal):
        return None
    cost = Decimal(cost_usd)
    return round_up(cost) if cost.is_finite() and cost > 0 else None
