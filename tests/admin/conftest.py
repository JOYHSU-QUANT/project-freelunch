"""A human at a terminal, and a ledger in the data folder."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from freelunch.admin.commands import main
from freelunch.ledger import Entry, Mark, create_ledger, ledger_path, open_ledger
from tests.conftest import ControlledClock


class Human:
    """Runs admin commands in this process and answers their prompt."""

    def __init__(self, clock: ControlledClock) -> None:
        self.clock = clock
        self.answer = "yes"
        self.prompts = 0
        self.at_prompt: Callable[[], object] = lambda: None

    def ask(self, prompt: str) -> str:
        self.prompts += 1
        self.at_prompt()
        return self.answer

    def run(self, *arguments: str, rename: Callable[[Path, Path], None] = os.rename) -> int:
        return main(arguments, self.clock, interactive=lambda: True, ask=self.ask, rename=rename)


def entries(path: Path, clock: ControlledClock) -> list[Entry]:
    with open_ledger(path, clock, read_only=True) as ledger:
        return ledger.entries()


@pytest.fixture
def human(clock: ControlledClock) -> Human:
    return Human(clock)


@pytest.fixture
def path(clock: ControlledClock) -> Path:
    """The new test ledger `main`, which is stopped and blocked since `START`."""
    path = ledger_path("main")
    path.parent.mkdir()
    create_ledger(path, clock, Mark.TEST)
    return path
