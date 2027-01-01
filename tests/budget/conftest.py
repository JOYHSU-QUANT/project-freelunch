"""A ledger that allows calls, and a gateway to a fake model paid from it."""

import os
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from freelunch.budget import CallRequest, Gateway, Reason, Rejected
from freelunch.ledger import Kind, open_ledger
from freelunch.llm import FakeModel, ModelRequest, Reply
from tests.conftest import ControlledClock
from tests.ledger.conftest import create_main
from tests.worker import CRASH

# With no prompt the input counts as 100 tokens, so this reserves 100 + 5 * 180 micro-USD.
REQUEST = CallRequest(("fake/small",), "", 180)
RESERVED = 1000
# Reserves exactly the limit of one call, US$0.10.
LARGEST = CallRequest(("fake/small",), "", 19_980)
OVER_THE_CALL_LIMIT = CallRequest(("fake/small",), "x", LARGEST.max_output_tokens)


class ActingModel(FakeModel):
    """Does something while the request is on its way."""

    def __init__(
        self, act: Callable[[], object], outcomes: Iterable[Reply | Exception] = ()
    ) -> None:
        super().__init__(outcomes)
        self._act = act

    def send(self, request: ModelRequest) -> Reply:
        self._act()
        return super().send(request)


def reason_of(outcome: object) -> Reason:
    assert isinstance(outcome, Rejected)
    assert outcome.detail
    return outcome.reason


def assert_rejected(gateway: Gateway, reason: Reason, request: CallRequest = REQUEST) -> None:
    assert reason_of(gateway.call(request)) is reason


def add_control(path: Path, clock: ControlledClock, kind: Kind) -> None:
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        {Kind.STOP: writer.stop, Kind.BLOCK: writer.block}[kind]("checking")


def stopped(path: Path, clock: ControlledClock) -> None:
    add_control(path, clock, Kind.STOP)


def blocked(path: Path, clock: ControlledClock) -> None:
    add_control(path, clock, Kind.BLOCK)


def read_only(path: Path, clock: ControlledClock) -> None:
    path.chmod(0o444)


def crash_during_a_call(path: str) -> None:
    """End this worker while the request is on its way."""
    model = ActingModel(lambda: os._exit(CRASH))
    Gateway(Path(path), ControlledClock(), model).call(REQUEST)


def open_for_calls(path: Path, clock: ControlledClock, month: int = 0, day: int = 0) -> None:
    """Record opening spend and clear both controls."""
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        writer.stop("to record opening spend")
        writer.opening_spend(month, day)
        writer.resume("ready")
        writer.lift("ready")


def open_main(clock: ControlledClock) -> Path:
    """The new test ledger `main`, which allows calls."""
    path = create_main(clock)
    open_for_calls(path, clock)
    return path


@pytest.fixture
def new_path(clock: ControlledClock) -> Path:
    """The new test ledger `main`, still stopped and blocked."""
    return create_main(clock)


@pytest.fixture
def path(new_path: Path, clock: ControlledClock) -> Path:
    open_for_calls(new_path, clock)
    return new_path


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def gateway(path: Path, clock: ControlledClock, model: FakeModel) -> Gateway:
    return Gateway(path, clock, model)
