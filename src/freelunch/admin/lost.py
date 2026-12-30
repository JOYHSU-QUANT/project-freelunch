"""What a restore leaves out of the ledger that it takes the place of."""

from collections import defaultdict
from itertools import takewhile

from freelunch.admin.inputs import usd
from freelunch.admin.plans import entry_line, month_lines, open_call_line, totals
from freelunch.ledger import Kind, Ledger

MONEY = (
    Kind.OPENING_SPEND,
    Kind.SETTLEMENT,
    Kind.CORRECTION,
    Kind.OTHER_COST,
    Kind.INCOME,
    Kind.REFUND,
    Kind.CREDIT_PURCHASE,
)


def lost_lines(restored: Ledger, old: Ledger) -> list[str]:
    """Every money entry only the old ledger has, with its corrections.

    Settled calls are summed by month. An open one is on its own, because an archived
    unrecorded-cost file can hold its cost too.
    A settlement or correction is on its own if the restored ledger has the call or entry it is for.
    """
    entries = old.entries()
    pairs = zip(entries, restored.entries(), strict=False)
    kept = sum(1 for _ in takewhile(lambda pair: pair[0] == pair[1], pairs))
    counted = totals(entries)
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
            lines += [entry_line(entry, counted.get(entry.id, amount)), *month_lines(months)]
    lines += [
        f"Settled model calls of {month}: {len(costs)}, which count as {usd(sum(costs))}"
        for month, costs in calls.items()
    ]
    lines += [open_call_line(call) for call in old.open_calls() if call.call_id in lost_calls]
    if not lines:
        return []
    return ["WARNING: the restored ledger will lack these entries of the old one:", *lines]
