"""What `budget` sends to a model and gets back, whichever provider answers."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ModelRequest:
    """One request. Any of the models may answer it."""

    models: tuple[str, ...]
    prompt: str
    max_output_tokens: int
    timeout_seconds: int


@dataclass(frozen=True)
class Reply:
    """A model's answer. `cost_usd` is what the provider reported, not yet checked."""

    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: object


class ModelError(Exception):
    """The request gave no answer, but the provider may still charge for it."""

    def __init__(self, message: str, cost_usd: object = None) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd  # What the provider reported, if anything.


class ModelTimeoutError(ModelError):
    """No answer came in time."""


class NotSentError(ModelError):
    """The request provably never left, e.g. because the connection was refused."""

    def __init__(self, message: str) -> None:
        super().__init__(message)  # It has no cost to report.


class ModelClient(Protocol):
    @property
    def real_provider(self) -> bool:
        """Whether calls cost real money, which needs a live ledger."""

    def send(self, request: ModelRequest) -> Reply:
        """Send the request exactly once, or raise a `ModelError`. Never retry."""
