"""Ledger names and where their files live."""

import re
from pathlib import Path

from freelunch.ledger.errors import InvalidLedgerNameError

FOLDER = Path("data")  # Under the working directory, where git ignores it.
SUFFIX = ".db"
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
WINDOWS_DEVICE = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]")


def check_name(name: str) -> None:
    if not NAME.fullmatch(name) or WINDOWS_DEVICE.fullmatch(name):
        raise InvalidLedgerNameError(
            f"{name!r} is not a ledger name: use 1 to 64 lowercase letters, digits, '_', and '-', "
            "starting with a letter or digit, and no Windows device name"
        )


def ledger_path(name: str) -> Path:
    """The ledger's final path, relative to the working directory."""
    check_name(name)
    return FOLDER / f"{name}{SUFFIX}"


def check_file_name(path: Path) -> None:
    """Git and the pre-commit hook recognize a ledger by its suffix, so no other is allowed."""
    if path.suffix != SUFFIX:
        raise InvalidLedgerNameError(f"{path.name!r} must end in {SUFFIX}")
    check_name(path.stem)
