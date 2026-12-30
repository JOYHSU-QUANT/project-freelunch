"""The file that keeps the cost of a call whose settlement could not be written."""

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from freelunch.ledger.errors import UnreadableLedgerError
from freelunch.ledger.files import flush
from freelunch.ledger.paths import unrecorded_path
from freelunch.ledger.store import UnrecordedLine

RESERVED_AT = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})T[0-9:.]+Z")


@dataclass(frozen=True)
class UnrecordedCost:
    call_id: str
    micro_usd: int
    reserved_at: str
    reason: str | None = None  # Why it is not the reported cost, for the settlement to store.

    @property
    def reserved_day(self) -> str | None:
        """The UTC day of the reservation, unless its time is not one."""
        time = RESERVED_AT.fullmatch(self.reserved_at)
        return time[1] if time else None


@dataclass(frozen=True)
class SavedLine:
    """One line of the file. Without a `cost` the line is damaged, and `text` may be anything."""

    line: UnrecordedLine
    text: bytes
    cost: UnrecordedCost | None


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
    flush(path, sync)


def read_unrecorded_costs(ledger: Path) -> list[SavedLine]:
    """Every line of the file, in order."""
    path = unrecorded_path(ledger)
    try:
        # A link could show the content of any other file.
        if not stat.S_ISREG(path.lstat().st_mode):
            raise UnreadableLedgerError(f"cannot read {path}: it is not a regular file")
        content = path.read_bytes()
    except OSError as error:
        raise UnreadableLedgerError(f"cannot read {path}: {error.strerror}") from error
    texts = content.split(b"\n")
    if not texts[-1]:  # What follows the newline that ends the last line.
        texts.pop()
    return [
        SavedLine(
            UnrecordedLine(path.name, number, hashlib.sha256(text).hexdigest()), text, _cost(text)
        )
        for number, text in enumerate(texts, 1)
    ]


def _cost(line: bytes) -> UnrecordedCost | None:
    """What an intact line holds, though its cost may be too large for the ledger.

    A line with any other value that the gateway never saves is not intact.
    """
    [checksum, _, text] = line.partition(b" ")
    if checksum != hashlib.sha256(text).hexdigest().encode():
        return None
    try:
        fields = json.loads(text)
        [call_id, micro_usd, reserved_at, reason] = [
            fields[name] for name in ("call_id", "cost_micro_usd", "reserved_at", "reason")
        ]
        texts = [call_id, reserved_at, *([] if reason is None else [reason])]
        blank = any(not value.encode().strip() for value in texts)
    except (AttributeError, KeyError, RecursionError, TypeError, ValueError):
        return None
    if blank or type(micro_usd) is not int or micro_usd < 0:
        return None
    return UnrecordedCost(call_id, micro_usd, reserved_at, reason)
