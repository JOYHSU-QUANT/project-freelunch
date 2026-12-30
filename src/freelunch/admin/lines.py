"""What a repair does with each line of an unrecorded-cost file."""

from dataclasses import dataclass
from enum import StrEnum

from freelunch.admin.inputs import usd
from freelunch.ledger import MAX_MICRO_USD, Entry, Kind, SavedLine


class Action(StrEnum):
    SETTLE = "to be settled"
    SKIP = "nothing to do"
    ASK = "needs a human"
    ARCHIVE = "cannot be handled in this ledger"


@dataclass(frozen=True)
class CheckedLine:
    """A saved line, what to do with it, and why."""

    saved: SavedLine
    action: Action
    why: str

    def __str__(self) -> str:
        return (
            f"Line {self.saved.line.number}: {content(self.saved)}: {self.action}, because"
            f" {self.why}"
        )


def content(saved: SavedLine) -> str:
    """What a line holds, or how it starts if it is damaged."""
    cost = saved.cost
    if cost is None:
        return f"starts with {saved.text[:200]!r}, SHA-256 {saved.line.sha256}"
    reason = f", because {cost.reason!r}" if cost.reason else ""
    return (
        f"call {cost.call_id!r}, reserved at {cost.reserved_at!r}, cost {usd(cost.micro_usd)}"
        f"{reason}"
    )


def check_lines(saved_lines: list[SavedLine], entries: list[Entry]) -> list[CheckedLine]:
    """Decide what to do with every line, in order, as if the ones before it were settled."""
    reserved = {entry.call_id: entry for entry in entries if entry.kind is Kind.RESERVATION}
    settled = {
        entry.call_id: entry.amount_micro_usd for entry in entries if entry.kind is Kind.SETTLEMENT
    }
    # No call can be reserved while the file exists, so an entry before the latest reservation
    # handled a line of an earlier file, even if that line looked the same.
    latest = max((entry.id for entry in reserved.values()), default=0)
    handled = {
        (entry.line_file, entry.line_number, entry.line_sha256): entry.id
        for entry in entries[latest:]
    }
    checked = []
    for saved in saved_lines:
        [cost, line] = saved.cost, saved.line
        handled_by = handled.get((line.file, line.number, line.sha256))
        if cost is not None and settled.get(cost.call_id) == cost.micro_usd:
            result = Action.SKIP, "the call is settled at this cost"
        elif handled_by is not None:
            result = Action.SKIP, f"entry {handled_by} handles this line"
        elif cost is None:
            result = Action.ASK, "it is damaged"
        elif cost.call_id not in reserved:
            result = Action.ARCHIVE, "the ledger does not have this call"
        elif cost.reserved_at != reserved[cost.call_id].written_at:
            result = Action.ASK, "the ledger has another time for this call"
        elif cost.call_id in settled:
            result = Action.ASK, "the call is settled at another cost"
        elif cost.micro_usd > MAX_MICRO_USD:
            result = Action.ASK, "the cost is too large to store"
        else:
            settled[cost.call_id] = cost.micro_usd
            result = Action.SETTLE, "the call is open"
        checked.append(CheckedLine(saved, *result))
    return checked
