"""A human at a terminal, and a ledger in the data folder."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from freelunch.admin.commands import main
from freelunch.ledger import Kind, flush_folder, ledger_path, unrecorded_path
from tests.conftest import ControlledClock
from tests.ledger.conftest import create_main, entries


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

    def run(
        self,
        *arguments: str,
        rename: Callable[[Path, Path], None] = os.rename,
        remove: Callable[[Path], None] = os.remove,
        flush: Callable[[Path], None] = flush_folder,
    ) -> int:
        return main(
            arguments,
            self.clock,
            interactive=lambda: True,
            ask=self.ask,
            rename=rename,
            remove=remove,
            flush=flush,
        )


def refused(human: Human, *arguments: str) -> bool:
    """Whether a command is refused before its prompt, without changing the ledger `main`."""
    path = ledger_path("main")
    files = [file for file in (path, unrecorded_path(path)) if file.exists()]
    before = [file.read_bytes() for file in files]
    human.prompts = 0
    status = human.run(*arguments)
    return (status, human.prompts, [file.read_bytes() for file in files]) == (1, 0, before)


def spending(path: Path, clock: ControlledClock) -> tuple[int | None, int | None]:
    """The monthly and daily amounts of the opening spend just entered."""
    latest = entries(path, clock)[-1]
    assert latest.kind is Kind.OPENING_SPEND
    return latest.amount_micro_usd, latest.daily_micro_usd


@pytest.fixture
def human(clock: ControlledClock) -> Human:
    return Human(clock)


@pytest.fixture
def path(clock: ControlledClock) -> Path:
    """The new test ledger `main`, which is stopped and blocked since `START`."""
    return create_main(clock)
