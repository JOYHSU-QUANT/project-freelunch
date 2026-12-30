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
    # On Linux and macOS a new file is safe only once its folder is flushed as well. Windows
    # cannot open a folder, and flushes only a file opened for writing.
    [targets, flags] = (
        ([path, path.parent], os.O_RDONLY) if os.name == "posix" else ([path], os.O_RDWR)
    )
    for target in targets:
        descriptor = os.open(target, flags)
        try:
            sync(descriptor)
        finally:
            os.close(descriptor)
