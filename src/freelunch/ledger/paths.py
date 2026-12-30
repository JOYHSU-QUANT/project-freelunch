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
BACKUP = ".backup-"
TIMESTAMP = re.compile(r"[0-9]{8}T[0-9]{12}Z")
COMPANIONS = ("-journal", "-wal", "-shm")
UNRECORDED = ".unrecorded"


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
    return _named(ledger, TEMPORARY, now)


def archive_path(ledger: Path, now: datetime) -> Path:
    """Where to move a ledger that another one takes the place of."""
    return _named(ledger, ARCHIVE, now)


def backup_path(ledger: Path, now: datetime) -> Path:
    """Where to save a copy of a ledger."""
    return _named(ledger, BACKUP, now)


def _named(ledger: Path, label: str, now: datetime) -> Path:
    return ledger.with_name(f"{ledger.name}{label}{now:%Y%m%dT%H%M%S%fZ}")


def companion_paths(ledger: Path) -> list[Path]:
    """What SQLite may leave beside a ledger, or beside an archived ledger or a backup."""
    return [ledger.with_name(ledger.name + suffix) for suffix in COMPANIONS]


def unrecorded_path(ledger: Path) -> Path:
    """Where the costs of calls whose settlement could not be written are saved.

    For an archived ledger, it is where that file was archived.
    """
    return ledger.with_name(ledger.name + UNRECORDED)


def temporary_files(ledger: Path) -> list[Path]:
    """What earlier attempts to prepare this ledger left behind."""
    return _starting_with(ledger, TEMPORARY)


def archived_files(ledger: Path) -> list[Path]:
    """Every archived file of the ledgers that had this name."""
    return _starting_with(ledger, ARCHIVE)


def backups(ledger: Path) -> list[Path]:
    """Every backup of the ledgers that had this name, oldest first."""
    return [file for file in _starting_with(ledger, BACKUP) if is_copy_name(file)]


def archived_ledgers(ledger: Path) -> list[Path]:
    """Every archived ledger that had this name, oldest first, without the files beside them."""
    return [file for file in archived_files(ledger) if is_copy_name(file)]


def archived_costs(ledger: Path) -> list[Path]:
    """The ledger names whose unrecorded-cost file was archived, oldest first.

    The archived ledger itself may be missing, after an interrupted attempt.
    """
    return [
        file.with_name(file.name.removesuffix(UNRECORDED))
        for file in archived_files(ledger)
        if file.name.endswith(UNRECORDED)
    ]


def unmatched_archives(ledger: Path) -> list[Path]:
    """Archived files other than unrecorded costs that have no archived ledger to belong to."""
    known = {unrecorded_path(file) for file in archived_costs(ledger)}
    for file in archived_ledgers(ledger):
        known |= {file, *companion_paths(file)}
    return [file for file in archived_files(ledger) if file not in known]


def journals_of(copy: Path) -> list[Path]:
    """The journals that a backup or an archived ledger may need to be whole.

    An interrupted archive leaves the ledger's journal at the final name, and repeating it archives
    that journal alone. It then belongs to the latest ledger archived before it.
    """
    journal = companion_paths(copy)[0]
    journals = [journal] if os.path.lexists(journal) else []
    [final_name, archived, _] = copy.name.partition(ARCHIVE)
    if not archived:
        return journals
    ledger = copy.with_name(final_name)
    ledgers = archived_ledgers(ledger)
    [suffix, *_] = COMPANIONS
    for file in [*archived_files(ledger), companion_paths(ledger)[0]]:
        owner = file.with_name(file.name.removesuffix(suffix))
        if owner == file or not os.path.lexists(file) or os.path.lexists(owner):
            continue
        earlier = [other for other in ledgers if owner == ledger or other.name < owner.name]
        if not earlier or earlier[-1] == copy:  # Without an earlier one, it may be any ledger's.
            journals.append(file)
    return journals


def is_copy_name(path: Path) -> bool:
    """Whether this is the name of a backup or an archived ledger."""
    for label in (ARCHIVE, BACKUP):
        [final_name, found, timestamp] = path.name.partition(label)
        if found and final_name.endswith(SUFFIX) and TIMESTAMP.fullmatch(timestamp):
            return True
    return False


def archived_month(file: Path) -> str | None:
    """The UTC month (`YYYY-MM`) an archived file was archived in, if its name has a valid time."""
    [_, _, rest] = file.name.partition(ARCHIVE)
    timestamp = TIMESTAMP.match(rest)
    return f"{rest[:4]}-{rest[4:6]}" if timestamp else None


def _starting_with(ledger: Path, label: str) -> list[Path]:
    # Unlike `Path.glob`, `listdir` never hides that the folder could not be read.
    names = sorted(os.listdir(ledger.parent))
    return [ledger.with_name(name) for name in names if name.startswith(ledger.name + label)]
