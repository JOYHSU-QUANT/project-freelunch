"""What every command shares: asking, and keeping other commands out."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from freelunch.clock import UtcClock
from freelunch.ledger import utc_day
from freelunch.state import hold_lock

CHANGED = "what was shown has changed since; run the command again"


class RefusedError(Exception):
    """The command wrote nothing, or not what it was asked to."""


@dataclass(frozen=True)
class Session:
    """The human at the terminal, and what a command needs from outside."""

    clock: UtcClock
    interactive: Callable[[], bool]
    ask: Callable[[str], str]
    rename: Callable[[Path, Path], None]
    remove: Callable[[Path], None]
    flush: Callable[[Path], None]  # A folder, after its files moved.

    @property
    def today(self) -> str:
        return utc_day(self.clock.now())

    def require_terminal(self) -> None:
        if not self.interactive():
            raise RefusedError("this command writes only from an interactive terminal")

    def confirm(self) -> None:
        try:
            answer = self.ask("Type yes to write this: ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer != "yes":
            raise RefusedError("nothing was written, because the answer was not yes")


def only_shown(*names: str) -> RefusedError:
    needed = " and ".join("--" + name.replace("_", "-") for name in names)
    return RefusedError(f"nothing was written, because that needs {needed}")


def admin_lock_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.admin-lock")


def admin_lock(path: Path) -> AbstractContextManager[None]:
    return hold_lock(
        admin_lock_path(path),
        "another admin command is running; finish or end it, then run this one again",
    )
