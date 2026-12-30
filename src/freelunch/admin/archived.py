"""The costs in archived unrecorded-cost files, which opening spend must not leave out."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from freelunch.admin.console import RefusedError
from freelunch.admin.inputs import ArchivedLine, usd
from freelunch.admin.lines import content
from freelunch.ledger import (
    Entry,
    Kind,
    Ledger,
    SavedLine,
    archived_at,
    archived_costs,
    read_unrecorded_costs,
    unmatched_archives,
    unrecorded_path,
)


@dataclass(frozen=True)
class ArchivedCost:
    """If a human stated only the day, `reserved_at` is the latest time that the call can have."""

    reserved_at: str
    micro_usd: int
    text: str
    missing: bool


@dataclass(frozen=True)
class Archived:
    """What opening spend shows about archived files, and what it needs to know from them."""

    lines: tuple[str, ...]
    missing: tuple[ArchivedCost, ...]  # Of the current UTC month, and not in the ledger.
    unexplained: tuple[str, ...]  # Damaged lines that may hold a call of this month.


def archived_spending(
    path: Path, ledger: Ledger, today: str, stated: list[ArchivedLine]
) -> Archived:
    """Every archived cost, grouped by the UTC month of its reservation."""
    explained = {f"{line.file}:{line.number}": line for line in stated}
    if len(explained) != len(stated):
        raise RefusedError("--archived-line names a line more than once")
    if any(line.day > today for line in stated):
        raise RefusedError("--archived-line names a day that has not begun")
    entries = ledger.entries()
    months: dict[str, list[ArchivedCost]] = defaultdict(list)
    unexplained, damaged, lines = [], [], []
    misdated: list[str] = []
    misdated_known: list[str] = []
    for archived in archived_costs(path):
        file = unrecorded_path(archived)
        archived_time = archived_at(file)
        saved_lines = read_unrecorded_costs(archived)
        if not saved_lines:
            lines.append(f"Archived without any costs: {file}")
        for saved in saved_lines:
            name = f"{file.name}:{saved.line.number}"
            state = _state(ledger, entries, saved, archived_time)
            text = f"  {name}: {content(saved)}{state and f'. {state}'}"
            cost = saved.cost
            day = cost.reserved_day if cost else None
            if cost and day:
                # No call can be reserved after its line was archived.
                if day > today or cost.reserved_at > (archived_time or cost.reserved_at):
                    (misdated_known if state else misdated).append(text)
                else:
                    months[day[:7]].append(
                        ArchivedCost(cost.reserved_at, cost.micro_usd, text, missing=not state)
                    )
            elif state:
                damaged.append(text)
            elif name in explained:
                line = explained.pop(name)
                text += f", stated as {usd(line.micro_usd)} on {line.day}"
                latest = f"{line.day}T23:59:59.999999Z"
                if archived_time and archived_time.startswith(line.day):
                    latest = archived_time
                months[line.day[:7]].append(
                    ArchivedCost(latest, line.micro_usd, text, missing=True)
                )
            else:
                damaged.append(text)
                if (archived_time or today)[:7] >= today[:7]:
                    unexplained.append(name)
    if explained:
        raise RefusedError(
            "these are not damaged archived lines that need a statement: " + ", ".join(explained)
        )
    for month, costs in sorted(months.items()):
        total = usd(sum(cost.micro_usd for cost in costs))
        lines += [f"Archived costs of {month}, {total} in total:", *(cost.text for cost in costs)]
        if month < today[:7]:
            lines += _entered(ledger, entries, month)
    if misdated:
        lines += [
            "Archived costs from a clock that ran ahead. Count each in the month it was really"
            " made, with the totals you enter or with other-cost:",
            *misdated,
        ]
    if misdated_known:
        lines += [
            "Archived costs from a clock that ran ahead, which this ledger already holds. Use"
            " settle for an open call, and enter nothing else for them:",
            *misdated_known,
        ]
    if damaged:
        lines += ["Damaged archived lines, with an unknown day or cost:", *damaged]
    lines += [f"Archived without its ledger: {file}" for file in unmatched_archives(path)]
    current = months.pop(today[:7], [])
    missing = tuple(cost for cost in current if cost.missing and cost.micro_usd)
    if missing:
        month = usd(sum(cost.micro_usd for cost in missing))
        day = usd(sum(cost.micro_usd for cost in missing if cost.reserved_at[:10] == today))
        lines.append(
            f"The ledger lacks {month} of these for this month and {day} for today. Add what the"
            " provider's totals lack to the totals you enter. For a test ledger, enter what is"
            " already counted plus these, unless an earlier opening spend includes them."
        )
    if months or damaged:
        lines.append(
            "Enter what the ledger lacks for earlier months with other-cost, but use settle for a"
            " call that is open in this ledger."
        )
    return Archived(tuple(lines), missing, tuple(unexplained))


def _state(
    ledger: Ledger, entries: list[Entry], saved: SavedLine, archived_time: str | None
) -> str:
    """What the ledger already holds for a line, or nothing."""
    cost = saved.cost
    if cost and any(
        (entry.kind, entry.call_id, entry.written_at)
        == (Kind.RESERVATION, cost.call_id, cost.reserved_at)
        for entry in entries
    ):
        for entry in entries:
            if entry.kind is Kind.SETTLEMENT and entry.call_id == cost.call_id:
                counted = usd(sum(ledger.counted_months(entry.id).values()))
                return f"This ledger has the call, settled by entry {entry.id}, now at {counted}"
        return "This ledger has the call, open and counted as its reservation"
    # No call can be reserved while a file waits, so an entry before the latest reservation of that
    # time handled a line of an earlier file, even if that line looked the same.
    before = [entry for entry in entries if entry.written_at <= (archived_time or "")]
    latest = max((entry.id for entry in before if entry.kind is Kind.RESERVATION), default=0)
    for entry in before[latest:]:
        if (entry.line_number, entry.line_sha256) == (saved.line.number, saved.line.sha256):
            return f"Entry {entry.id} of this ledger handles the line"
    return ""


def _entered(ledger: Ledger, entries: list[Entry], month: str) -> list[str]:
    """What a human already entered for an earlier month, which may include its archived costs."""
    lines = []
    for entry in entries:
        amount = None
        if entry.kind is Kind.OPENING_SPEND and entry.written_at[:7] == month:
            amount = entry.amount_micro_usd
        elif entry.kind is Kind.OTHER_COST:
            amount = ledger.counted_months(entry.id).get(month)
        if amount is not None:
            reason = f", because {entry.reason!r}" if entry.reason else ""
            lines.append(f"    entry {entry.id}: {entry.kind}{reason}: {usd(amount)}")
    if not lines:
        return []
    return ["  Already entered for this month, so do not enter these again:", *lines]
