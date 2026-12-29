"""The file that keeps the cost of a call whose settlement could not be written."""

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from freelunch.ledger.errors import UnreadableLedgerError
from freelunch.ledger.paths import unrecorded_path


@dataclass(frozen=True)
class UnrecordedCost:
    call_id: str
    micro_usd: int
    reserved_at: str
    reason: str | None = None  # Why it is not the reported cost, for the settlement to store.


def has_unrecorded_costs(ledger: Path, *, look: Callable[[Path], object] = os.lstat) -> bool:
    """Whether a cost waits for a repair. A broken link counts, because nothing explains it."""
    path = unrecorded_path(ledger)
    try:
        look(path)
    except FileNotFoundError:
        return False
    except OSError as error:  # Not being able to look does not mean there is none.
        raise UnreadableLedgerError(f"cannot check {path}: {error.strerror}") from error
    return True


def save_unrecorded_cost(
    ledger: Path, cost: UnrecordedCost, *, sync: Callable[[int], None] = os.fsync
) -> None:
    """Append one line and return only once it is on disk.

    A line is the SHA-256 of its JSON text, a space, and that text.
    """
    text = json.dumps(
        {
            "call_id": cost.call_id,
            "cost_micro_usd": cost.micro_usd,
            "reserved_at": cost.reserved_at,
            "reason": cost.reason,
        }
    )
    line = f"{hashlib.sha256(text.encode()).hexdigest()} {text}\n".encode()
    path = unrecorded_path(ledger)
    with path.open("a+b") as file:
        if file.tell():
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":  # An earlier write stopped partway through its line.
                line = b"\n" + line
        file.write(line)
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
