"""A model that never leaves this process and costs nothing real."""

from collections.abc import Iterable
from decimal import Decimal

from freelunch.llm.client import ModelRequest, Reply

INPUT_USD = Decimal("0.000001")  # The list price of `fake/small`, whichever model is asked.
OUTPUT_USD = Decimal("0.000005")
TEXT = "This is a fake reply."


class FakeModel:
    """Gives the outcomes it was made with, in order, then an ordinary reply to every request."""

    real_provider = False

    def __init__(self, outcomes: Iterable[Reply | Exception] = ()) -> None:
        self._outcomes = iter(outcomes)
        self.requests: list[ModelRequest] = []

    def send(self, request: ModelRequest) -> Reply:
        self.requests.append(request)
        outcome = next(self._outcomes, None) or _reply(request)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _reply(request: ModelRequest) -> Reply:
    """One token per word."""
    words = TEXT.split()[: request.max_output_tokens]
    input_tokens = len(request.prompt.split())
    return Reply(
        text=" ".join(words),
        model=request.models[0],
        input_tokens=input_tokens,
        output_tokens=len(words),
        cost_usd=input_tokens * INPUT_USD + len(words) * OUTPUT_USD,
    )
