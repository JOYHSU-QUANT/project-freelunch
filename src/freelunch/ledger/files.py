"""What the ledger's files need beyond reading and writing them."""

import os
import stat
from collections.abc import Callable
from pathlib import Path

from freelunch.ledger.errors import UnreadableLedgerError


def holds_a_write(journal: Path) -> bool:
    """Whether undoing an interrupted write may need this journal.

    SQLite fills in the start of a journal only just before it changes the ledger. A crash before
    that leaves an empty or zeroed start, which SQLite ignores.
    """
    try:
        if not stat.S_ISREG(journal.lstat().st_mode):
            return True
        with journal.open("rb") as file:
            return file.read(1) not in (b"", b"\0")
    except OSError as error:
        raise UnreadableLedgerError(f"cannot read {journal}: {error.strerror}") from error


def flush(path: Path, sync: Callable[[int], None]) -> None:
    """Return only once a file is on disk under its name."""
    # Windows flushes only a file opened for writing.
    _flush_each([path], os.O_RDONLY if os.name == "posix" else os.O_RDWR, sync)
    flush_folder(path.parent, sync)


def flush_folder(folder: Path, sync: Callable[[int], None] = os.fsync) -> None:
    """Return only once the names of a folder's files are on disk, on Linux and macOS.

    Windows cannot open a folder, so there this does nothing.
    """
    _flush_each([folder] if os.name == "posix" else [], os.O_RDONLY, sync)


def _flush_each(targets: list[Path], flags: int, sync: Callable[[int], None]) -> None:
    for target in targets:
        descriptor = os.open(target, flags)
        try:
            sync(descriptor)
        finally:
            os.close(descriptor)
