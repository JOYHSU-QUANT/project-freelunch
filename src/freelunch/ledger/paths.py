"""Ledger names and the names of the files beside a ledger."""

import os
import re
from datetime import datetime
from pathlib import Path

from freelunch.ledger.errors import InvalidLedgerNameError

FOLDER = Path("data")  # Under the working directory, where git ignores it.
SUFFIX = ".db"
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
WINDOWS_DEVICE = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]")
TEMPORARY = ".tmp-"
ARCHIVE = ".archive-"
TIMESTAMP = re.compile(r"[0-9]{8}T[0-9]{12}Z")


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


def check_new_file_name(path: Path) -> None:
    """A new ledger may also have the temporary name it is prepared under."""
    [final_name, temporary, timestamp] = path.name.partition(TEMPORARY)
    if temporary and not TIMESTAMP.fullmatch(timestamp):
        raise InvalidLedgerNameError(f"{path.name!r} has no valid timestamp")
    check_file_name(Path(final_name))


def temporary_path(ledger: Path, now: datetime) -> Path:
    """Where to prepare a ledger before it gets its final name."""
    return ledger.with_name(f"{ledger.name}{TEMPORARY}{now:%Y%m%dT%H%M%S%fZ}")


def companion_paths(ledger: Path) -> list[Path]:
    """What SQLite may leave beside a ledger."""
    return [ledger.with_name(ledger.name + suffix) for suffix in ("-journal", "-wal", "-shm")]


def unrecorded_path(ledger: Path) -> Path:
    """Where the costs of calls whose settlement could not be written are saved."""
    return ledger.with_name(f"{ledger.name}.unrecorded")


def temporary_files(ledger: Path) -> list[Path]:
    """What earlier attempts to prepare this ledger left behind."""
    return _starting_with(ledger, TEMPORARY)


def archived_files(ledger: Path) -> list[Path]:
    """Every archived file of the ledgers that had this name."""
    return _starting_with(ledger, ARCHIVE)


def _starting_with(ledger: Path, label: str) -> list[Path]:
    # Unlike `Path.glob`, `listdir` never hides that the folder could not be read.
    names = sorted(os.listdir(ledger.parent))
    return [ledger.with_name(name) for name in names if name.startswith(ledger.name + label)]
