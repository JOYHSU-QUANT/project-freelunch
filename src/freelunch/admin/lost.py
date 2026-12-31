"""What a restore leaves out of the ledger that it takes the place of."""

from collections import defaultdict
from itertools import takewhile

from freelunch.admin.inputs import usd
from freelunch.admin.plans import entry_line, month_lines, open_call_line, totals
from freelunch.ledger import Entry, Kind, Ledger

ADDED = (Kind.OTHER_COST, Kind.INCOME, Kind.REFUND, Kind.CREDIT_PURCHASE)  # Twice counts twice.
MONEY = (Kind.OPENING_SPEND, Kind.SETTLEMENT, Kind.CORRECTION, *ADDED)


def lost_lines(restored: Ledger, old: Ledger) -> list[str]:
    """Every money entry only the old ledger has, with its corrections.

    Settled calls are summed by month. An open one is on its own, because an archived
    unrecorded-cost file can hold its cost too.
    A settlement or correction is on its own if the restored ledger has the call or entry it is for.
    """
    [entries, others] = old.entries(), restored.entries()
    pairs = zip(entries, others, strict=False)
    kept = sum(1 for _ in takewhile(lambda pair: pair[0] == pair[1], pairs))
    counted = totals(entries)
    # A human can have entered these again after an earlier replace or restore.
    same = defaultdict(list)
    amounts = totals(others)
    for entry in others[kept:]:
        if entry.kind in ADDED:
            same[_content(restored, entry, amounts[entry.id])].append(entry.id)
    settled = {entry.call_id: entry.id for entry in entries if entry.kind is Kind.SETTLEMENT}
    lost_calls = {entry.call_id for entry in entries[kept:] if entry.kind is Kind.RESERVATION}
    calls: dict[str, list[int]] = defaultdict(list)
    lines = []
    for entry in entries[kept:]:
        if entry.kind is Kind.RESERVATION:
            if settlement := settled.get(entry.call_id):
                calls[entry.written_at[:7]].append(counted[settlement])
        elif entry.kind is Kind.SETTLEMENT and entry.call_id in lost_calls:
            continue
        elif entry.kind is Kind.CORRECTION and (entry.original_id or 0) > kept:
            continue
        elif entry.kind in MONEY:
            correction = entry.kind is Kind.CORRECTION
            months = old.months(entry.id) if correction else old.counted_months(entry.id)
            amount = entry.amount_micro_usd or 0
            total = counted.get(entry.id, amount)
            line = entry_line(entry, total)
            if entry.kind in ADDED and (ids := same[_content(old, entry, total)]):
                line += f". Enter it only if it is not the same as the restored entry {ids.pop(0)}"
            lines += [line, *month_lines(months)]
    lines += [
        f"Settled model calls of {month}: {len(costs)}, which count as {usd(sum(costs))}"
        for month, costs in calls.items()
    ]
    lines += [open_call_line(call) for call in old.open_calls() if call.call_id in lost_calls]
    if not lines:
        return []
    if len(others) > kept:
        lines.append(
            "WARNING: the restored ledger has entries that the old one lacks, so what was entered"
            " again after an earlier replace or restore can already be in it in another form. Check"
            " before you enter any of these."
        )
    return ["WARNING: the restored ledger will lack these entries of the old one:", *lines]


def _content(ledger: Ledger, entry: Entry, total: int) -> tuple[object, ...]:
    """What makes two entries the same to a human, with their corrections."""
    return entry.kind, entry.reason, total, tuple(ledger.counted_months(entry.id).items())
