"""File locks that never wait, and that the operating system releases after a crash."""

import os
import sys
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path


class LockHeldError(Exception):
    """Someone else holds the lock."""


if sys.platform == "win32":
    import msvcrt

    def _lock(descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)  # It locks from the current position.
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)

    def _unlock(descriptor: int) -> None:
        # Windows may release the lock of a closed file only later.
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)

    _HELD = PermissionError
else:
    import fcntl

    def _lock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_UN)

    _HELD = BlockingIOError


@contextmanager
def hold_lock(path: Path, held: str) -> Iterator[None]:
    """Hold the lock on a file, which is created if missing and never deleted.

    If someone else holds it, raise `LockHeldError` at once with the message `held`.
    """
    with path.open("ab") as file:
        try:
            _lock(file.fileno())
        except _HELD as error:
            raise LockHeldError(f"{held} ({path.resolve()} is locked)") from error
        try:
            yield
        finally:
            _unlock(file.fileno())


def run_lock(ledger: Path) -> AbstractContextManager[None]:
    """The lock a run holds while it is active, and `admin` holds for entries no run may overlap."""
    return hold_lock(ledger.with_name(f"{ledger.name}.lock"), "a run or an admin command is active")
