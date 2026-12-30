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
    Spending,
    archived_costs,
    archived_month,
    read_unrecorded_costs,
    unmatched_archives,
    unrecorded_path,
)


@dataclass(frozen=True)
class Archived:
    """What opening spend shows about archived files, and what it needs to know from them."""

    lines: tuple[str, ...]
    counted: Spending  # What was reserved in the current UTC month and day.
    unexplained: tuple[str, ...]  # Damaged lines that may hold a call of this month.


def archived_spending(
    path: Path, entries: list[Entry], today: str, stated: list[ArchivedLine]
) -> Archived:
    """Every archived cost, grouped by the UTC month of its reservation."""
    explained = {f"{line.file}:{line.number}": line for line in stated}
    if len(explained) != len(stated):
        raise RefusedError("--archived-line names a line more than once")
    if any(line.day > today for line in stated):
        raise RefusedError("--archived-line names a day that has not begun")
    reserved_at = {
        entry.call_id: entry.written_at for entry in entries if entry.kind is Kind.RESERVATION
    }
    settled = {
        entry.call_id: f"settled at {usd(entry.amount_micro_usd)} by entry {entry.id}"
        for entry in entries
        if entry.kind is Kind.SETTLEMENT and entry.amount_micro_usd is not None
    }
    months: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
    unexplained, damaged, lines = [], [], []
    for ledger in archived_costs(path):
        file = unrecorded_path(ledger)
        saved_lines = read_unrecorded_costs(ledger)
        if not saved_lines:
            lines.append(f"Archived without any costs: {file}")
        for saved in saved_lines:
            name = f"{file.name}:{saved.line.number}"
            text = f"  {name}: {content(saved)}"
            if saved.cost and reserved_at.get(saved.cost.call_id) == saved.cost.reserved_at:
                state = settled.get(saved.cost.call_id, "open and counted as its reservation")
                text += f". This ledger has the call, {state}"
            if saved.cost and (day := saved.cost.reserved_day):
                months[day[:7]].append((day, saved.cost.micro_usd, text))
            elif name in explained:
                line = explained.pop(name)
                text += f", stated as {usd(line.micro_usd)} on {line.day}"
                months[line.day[:7]].append((line.day, line.micro_usd, text))
            else:
                damaged.append(text)
                # A line cannot hold a call reserved after its file was archived.
                if (archived_month(file) or today) >= today[:7]:
                    unexplained.append(name)
    if explained:
        raise RefusedError(f"these are not damaged archived lines: {', '.join(explained)}")
    for month, costs in sorted(months.items()):
        total = usd(sum(cost for _, cost, _ in costs))
        lines += [f"Archived costs of {month}, {total} in total:", *(text for *_, text in costs)]
    if damaged:
        lines += ["Damaged archived lines, with an unknown day or cost:", *damaged]
    lines += [f"Archived without its ledger: {file}" for file in unmatched_archives(path)]
    current = months.pop(today[:7], [])
    month_total = sum(cost for _, cost, _ in current)
    day_total = sum(cost for day, cost, _ in current if day == today)
    if current:
        lines.append(
            f"Of these, this month: {usd(month_total)}, and today: {usd(day_total)}. Add what the"
            " provider's totals lack to the totals you enter."
        )
    if months or damaged:
        lines.append(
            "Enter what the ledger lacks for earlier months with other-cost, but use settle for a"
            " call that is open in this ledger."
        )
    return Archived(tuple(lines), Spending(month_total, day_total), tuple(unexplained))
