"""What each command that adds an entry to an existing ledger shows and writes after a `yes`."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from freelunch.admin.archived import ArchivedCost, archived_spending
from freelunch.admin.console import RefusedError
from freelunch.admin.inputs import months_through, usd
from freelunch.admin.lines import Action, CheckedLine, check_lines
from freelunch.ledger import (
    Entry,
    Kind,
    Ledger,
    OpenCall,
    Spending,
    UnrecordedCost,
    UnrecordedLine,
    Writer,
    check_cost_months,
    check_received_month,
    has_unrecorded_costs,
    read_unrecorded_costs,
    split_evenly,
    unrecorded_path,
)


@dataclass(frozen=True)
class Plan:
    """What the human confirms. The lines must show every value that `append` writes.

    So two plans with the same lines are equal. Without `append`, there is nothing to confirm.
    """

    lines: tuple[str, ...]
    append: Callable[[Writer], int] | None = field(default=None, compare=False)
    refusal: str | None = None  # Why there is no `append` although every input was given.


@dataclass(frozen=True)
class Command:
    """A command that appends one entry after a confirmation."""

    options: tuple[str, ...]  # Without all of these, the command only shows.
    plan: Callable[[Path, Ledger, str, argparse.Namespace], Plan]
    needs_run_lock: bool = True


def describe(path: Path, ledger: Ledger, today: str) -> list[str]:
    return [
        f"Ledger: {path.resolve()} ({ledger.mark})",
        f"UTC date: {today}",
        *control_lines(ledger),
    ]


def control_lines(ledger: Ledger) -> list[str]:
    return [
        *_active_lines("Stop", ledger.active(Kind.STOP)),
        *_active_lines("Block", ledger.active(Kind.BLOCK)),
    ]


def _active_lines(name: str, active: list[Entry]) -> list[str]:
    """All of them, because one resume or lift ends them all."""
    return [
        f"{name}: active since {entry.written_at}, because {entry.reason!r}{_overrun(entry)}"
        for entry in active
    ] or [f"{name}: not active"]


def _overrun(entry: Entry) -> str:
    if entry.amount_micro_usd is None or entry.reserved_micro_usd is None:
        return ""
    cost, reserved = usd(entry.amount_micro_usd), usd(entry.reserved_micro_usd)
    return f" (call {entry.call_id!r} cost {cost} with {reserved} reserved)"


def _plan_control(
    append: Callable[[Writer, str], int],
    path: Path,
    ledger: Ledger,
    today: str,
    options: argparse.Namespace,
) -> Plan:
    lines = describe(path, ledger, today)
    reason = options.reason
    if not is_complete(options):
        return Plan(tuple(lines))
    lines.append(f"New entry: {options.command}, because {reason!r}")
    return Plan(tuple(lines), lambda writer: append(writer, reason))


def _plan_opening_spend(
    path: Path, ledger: Ledger, today: str, options: argparse.Namespace
) -> Plan:
    if has_unrecorded_costs(path):
        # Its calls still count as their reservations, which a repair can lower.
        raise RefusedError(
            f"the unrecorded costs in {unrecorded_path(path)} must be repaired first,"
            " with the repair command"
        )
    archived = archived_spending(path, ledger, today, options.archived_line)
    counted = ledger.counted_for_opening_spend(today)
    lines = describe(path, ledger, today)
    lines += [
        f"Already counted this month: {usd(counted.month_micro_usd)}",
        f"Already counted today: {usd(counted.day_micro_usd)}",
    ]
    open_calls = ledger.open_calls()
    current = [call for call in open_calls if call.reserved_at[:7] == today[:7]]
    if current:
        lines += [
            "WARNING: these calls are open and count as their reservations. If you know what one"
            " cost, use settle first, because opening spend is wrong once that changes:",
            *map(_open_call_line, current),
        ]
    earlier = [call for call in open_calls if call not in current]
    if earlier:
        lines += [
            "WARNING: these calls of earlier months are open, and the next run settles them at"
            " their reservations. If you know what one cost, use settle now. Never enter one with"
            " other-cost, which would count it twice:",
            *map(_open_call_line, earlier),
        ]
    lines += archived.lines
    if not is_complete(options):
        return Plan(tuple(lines))
    if archived.unexplained:
        return Plan(
            tuple(lines),
            refusal="nothing was written; state the UTC day and cost of the call in each of these"
            " lines with --archived-line FILE:LINE:YYYY-MM-DD:USD, and if this ledger has the call,"
            " correct it with settle and state 0 as the cost, so it does not count twice: "
            + ", ".join(archived.unexplained),
        )
    month_missing = options.month_total_usd - counted.month_micro_usd
    day_missing = options.day_total_usd - counted.day_micro_usd
    day = max(day_missing, 0)
    month = max(month_missing, day)
    lines += [
        _amount_line("month", options.month_total_usd, month_missing, month),
        _amount_line("day", options.day_total_usd, day_missing, day),
        *_archived_warnings(ledger, today, Spending(month, day), archived.missing),
    ]
    return Plan(tuple(lines), lambda writer: writer.opening_spend(month, day))


def _archived_warnings(
    ledger: Ledger, today: str, new: Spending, missing: tuple[ArchivedCost, ...]
) -> list[str]:
    """Only opening spend can count an archived cost of this month whose call the ledger lacks."""
    entries = [entry for entry in ledger.entries() if entry.kind is Kind.OPENING_SPEND]
    warnings = []
    for period, start, amount, spent in (
        (
            "month",
            today[:7],
            new.month_micro_usd,
            [(entry.written_at, entry.amount_micro_usd or 0) for entry in entries],
        ),
        (
            "day",
            today,
            new.day_micro_usd,
            [(entry.written_at, entry.daily_micro_usd or 0) for entry in entries],
        ),
    ):
        costs = [cost for cost in missing if cost.reserved_at.startswith(start)]
        earlier = [(time, spending) for time, spending in spent if time.startswith(start)]
        # Opening spend cannot include a call reserved after it, so check from each one on, too.
        for since in ["", *(time for time, _ in earlier)]:
            least = sum(cost.micro_usd for cost in costs if cost.reserved_at > since)
            total = amount + sum(spending for time, spending in earlier if time > since)
            if total < least:
                after = f" after {since}" if since else ""
                warnings.append(
                    f"WARNING: opening spend for the {period}{after} would be {usd(total)} in all,"
                    f" below the {usd(least)} of archived costs{after} that this ledger lacks, so"
                    " it may leave some out"
                )
                break
    return warnings


def _amount_line(period: str, total: int, missing: int, recorded: int) -> str:
    raised = f", raised from {usd(missing)}" if recorded != missing else ""
    return f"New opening spend for the {period}: {usd(recorded)}{raised} (total {usd(total)})"


def _money_lines(
    name: str,
    options: argparse.Namespace,
    months: dict[str, int] | None = None,
    original: Entry | None = None,
) -> list[str]:
    """What a new entry stores, from the amount to what counts in each month."""
    if options.amount_usd == 0:
        raise RefusedError("the amount must be above zero")
    return [
        f"New {name}: {usd(options.amount_usd)}, because {options.reason!r}",
        _conversion_line(options, original),
        *month_lines(months or {}),
    ]


def _conversion_line(options: argparse.Namespace, original: Entry | None = None) -> str:
    if options.conversion is not None:
        return f"Conversion: {options.conversion!r}"
    if original is not None and original.conversion is not None:
        return "Conversion: none, although the original has one"
    return "Conversion: none, so it was paid in USD"


def _months(options: argparse.Namespace) -> list[str]:
    months = months_through(options.month, options.through or options.month)
    if not months:
        raise RefusedError(f"{options.through} is before {options.month}")
    return months


def month_lines(months: dict[str, int]) -> list[str]:
    return [f"  {month}: {usd(amount)}" for month, amount in months.items()]


def _plan_other_cost(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    if not is_complete(options):
        return Plan(tuple(lines))
    months = _months(options)
    check_cost_months(months, today)
    shares = split_evenly(options.amount_usd, months)
    lines += _money_lines("other cost", options, shares)
    return Plan(
        tuple(lines),
        lambda writer: writer.other_cost(
            options.amount_usd, months, reason=options.reason, conversion=options.conversion
        ),
    )


def _plan_income(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    if not is_complete(options):
        return Plan(tuple(lines))
    check_received_month(options.month, today)
    lines += _money_lines("income", options, {options.month: options.amount_usd})
    return Plan(
        tuple(lines),
        lambda writer: writer.income(
            options.amount_usd, options.month, reason=options.reason, conversion=options.conversion
        ),
    )


def _plan_credit_purchase(
    path: Path, ledger: Ledger, today: str, options: argparse.Namespace
) -> Plan:
    lines = describe(path, ledger, today)
    if not is_complete(options):
        return Plan(tuple(lines))
    lines += [
        *_money_lines("credit purchase", options),
        "It is not a cost. Record its fee with other-cost.",
    ]
    return Plan(
        tuple(lines),
        lambda writer: writer.credit_purchase(
            options.amount_usd, reason=options.reason, conversion=options.conversion
        ),
    )


REFUNDABLE = (Kind.SETTLEMENT, Kind.OTHER_COST, Kind.INCOME)
CORRECTABLE = (*REFUNDABLE, Kind.REFUND)


def _entries(ledger: Ledger) -> list[Entry]:
    """Every entry, each with the conversion of its latest correction that has one."""
    entries = ledger.entries()
    for entry in entries:
        if entry.kind is Kind.CORRECTION and entry.original_id and entry.conversion:
            index = entry.original_id - 1  # The IDs have no gaps.
            entries[index] = replace(entries[index], conversion=entry.conversion)
    return entries


def totals(entries: list[Entry]) -> dict[int, int]:
    """What each entry with an amount counts for with its corrections, by its ID."""
    totals: dict[int, int] = {}
    for entry in entries:
        if entry.amount_micro_usd is not None:
            counted_in = entry.original_id if entry.kind is Kind.CORRECTION else None
            entry_id = counted_in or entry.id
            totals[entry_id] = totals.get(entry_id, 0) + entry.amount_micro_usd
    return totals


def entry_line(entry: Entry, total: int) -> str:
    details = {
        "of entry": entry.original_id,
        "for call": entry.call_id and repr(entry.call_id),
        "because": entry.reason and repr(entry.reason),
        "converted from": entry.conversion and repr(entry.conversion),
    }
    shown = "".join(f", {name} {value}" for name, value in details.items() if value)
    return f"Entry {entry.id}: {entry.kind} on {entry.written_at[:10]}{shown}: {usd(total)}"


def _original(
    entries: list[Entry], original_id: int, kinds: tuple[Kind, ...], change: str
) -> Entry:
    if original_id > len(entries):
        raise RefusedError(f"there is no entry {original_id}")
    original = entries[original_id - 1]  # The IDs have no gaps.
    if original.kind not in kinds:
        raise RefusedError(
            f"entry {original_id} is a {original.kind} entry, which cannot be {change}"
        )
    return original


def _refunds(entries: list[Entry], original_id: int) -> list[Entry]:
    return [
        entry for entry in entries if entry.kind is Kind.REFUND and entry.original_id == original_id
    ]


def _refund_warnings(original: dict[str, int], refunds: list[dict[str, int]]) -> list[str]:
    """Warn about refunds above their original, in total or else in one of its months."""
    refunded = sum(sum(months.values()) for months in refunds)
    counted = sum(original.values())
    if refunded > counted:
        return [f"WARNING: the refunds total {usd(refunded)}, above the original {usd(counted)}"]
    warnings = []
    for month, amount in original.items():
        in_month = sum(months.get(month, 0) for months in refunds)
        if in_month > amount + len(refunds):  # Splitting can add one micro-USD to each.
            warnings.append(
                f"WARNING: the refunds for {month} are {usd(in_month)}, above its {usd(amount)}"
            )
    return warnings


def _choices(entries: list[Entry], kinds: tuple[Kind, ...]) -> list[str]:
    counted = totals(entries)
    choices = [entry_line(entry, counted[entry.id]) for entry in entries if entry.kind in kinds]
    return ["Entries to choose from:", *choices] if choices else ["No entries to choose from"]


def _plan_refund(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    entries = _entries(ledger)
    if options.original is None:
        return Plan((*lines, *_choices(entries, REFUNDABLE)))
    original = _original(entries, options.original, REFUNDABLE, "refunded")
    counted = ledger.counted_months(original.id)
    lines += [entry_line(original, sum(counted.values())), *month_lines(counted)]
    earlier = []
    for refund in _refunds(entries, original.id):
        earlier.append(ledger.counted_months(refund.id))
        lines.append(f"Earlier refund: {entry_line(refund, sum(earlier[-1].values()))}")
    if not is_complete(options):
        return Plan(tuple(lines))
    months = _refunded_months(counted, options)
    shares = ledger.refund_months(original.id, options.amount_usd, months)
    lines += [
        *_money_lines(f"refund of entry {original.id}", options, shares, original),
        *_refund_warnings(counted, [*earlier, shares]),
    ]
    return Plan(
        tuple(lines),
        lambda writer: writer.refund(
            original.id,
            options.amount_usd,
            months=months,
            reason=options.reason,
            conversion=options.conversion,
        ),
    )


def _refunded_months(counted: dict[str, int], options: argparse.Namespace) -> list[str]:
    """The months a refund is for, which must be given if the original counts in several."""
    if options.month is None:
        if options.through is not None:
            raise RefusedError("--through needs --month")
        if len(counted) > 1:
            raise RefusedError(
                "the original counts in several months, so say which ones the refund is for;"
                f" all of them are --month {min(counted)} --through {max(counted)}"
            )
        return list(counted)
    months = _months(options)
    if not counted.keys() >= set(months):
        raise RefusedError("the refunded months must be months the original counts in")
    return months


def _plan_correction(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    entries = _entries(ledger)
    if options.original is None:
        return Plan((*lines, *_choices(entries, CORRECTABLE)))
    original = _original(entries, options.original, CORRECTABLE, "corrected")
    return _correction(lines, ledger, today, entries, original, options)


def _correction(
    lines: list[str],
    ledger: Ledger,
    today: str,
    entries: list[Entry],
    original: Entry,
    options: argparse.Namespace,
    line: UnrecordedLine | None = None,
) -> Plan:
    """Add the correction of `original` to the lines. Only one that names a line may be zero."""
    counted = ledger.counted_months(original.id)
    total = sum(counted.values())
    lines += [entry_line(original, total), *month_lines(counted)]
    if not is_complete(options):
        return Plan(tuple(lines))
    amount = options.amount_usd
    difference = amount - total
    if difference == 0 and line is None:
        raise RefusedError(f"entry {original.id} already counts as {usd(amount)}")
    if difference and amount and original.conversion and options.conversion is None:
        raise RefusedError(
            f"entry {original.id} was converted from another currency, so another amount"
            " needs --conversion, with the correct command"
        )
    changes = ledger.correction_months(original.id, amount)
    corrected = {month: counted[month] + changes[month] for month in counted}
    refunded_id = original.original_id or original.id
    [refunded, *refunds] = [
        corrected if entry_id == original.id else ledger.counted_months(entry_id)
        for entry_id in (refunded_id, *(refund.id for refund in _refunds(entries, refunded_id)))
    ]
    lines += [
        f"New correction of entry {original.id}: {usd(difference)}, which makes it {usd(amount)},"
        f" because {options.reason!r}",
        _conversion_line(options, original),
        *month_lines(changes),
        *_refund_warnings(refunded, refunds),
        *_block_line(ledger, original.call_id, amount),
        *_opening_spend_warning(entries, original.call_id, -difference, today),
    ]
    return Plan(
        tuple(lines),
        lambda writer: writer.correct(
            original.id, amount, line=line, reason=options.reason, conversion=options.conversion
        ),
    )


def _block_line(ledger: Ledger, call_id: str | None, cost: int) -> list[str]:
    reserved = ledger.overrun_reservation(call_id, cost)
    if reserved is None:
        return []
    return [f"New block: call {call_id!r} would cost {usd(cost)} with {usd(reserved)} reserved"]


def _find_call(entries: list[Entry], kind: Kind, call_id: str | None) -> Entry | None:
    """The reservation or settlement of a call."""
    found = (entry for entry in entries if entry.kind is kind and entry.call_id == call_id)
    return next(found, None)


def _opening_spend_warning(
    entries: list[Entry], call_id: str | None, lowered_by: int, today: str
) -> list[str]:
    """Opening spend left out what a call counted for then, so lowering the call leaves a gap."""
    reservation = _find_call(entries, Kind.RESERVATION, call_id)
    if reservation is None or lowered_by <= 0:
        return []
    month = reservation.written_at[:7]
    if not any(
        entry.kind is Kind.OPENING_SPEND and entry.written_at[:7] == month
        for entry in entries[reservation.id :]
    ):
        return []
    return [
        "WARNING: opening spend was entered after this call and may have left out more for it, so"
        f" this can leave up to {usd(lowered_by)} uncounted; {_how_to_add_missing(month, today)}"
    ]


def _how_to_add_missing(month: str, today: str) -> str:
    """Opening spend counts in the month it is written, so it cannot fill an earlier one."""
    if month == today[:7]:
        return "stop, then run opening-spend again with the provider's totals"
    return f"compare {month!r} with the provider's total and enter what is missing with other-cost"


def _open_call_line(call: OpenCall) -> str:
    return (
        f"Open call {call.call_id!r}, reserved at {call.reserved_at}:"
        f" {usd(call.reserved_micro_usd)} reserved"
    )


ARCHIVE_THE_FILE = (
    "run backup, then restore from that backup, which archives the file for opening-spend to show"
)


def _line_for_a_human(path: Path, entries: list[Entry], number: int) -> CheckedLine:
    """The line with this number, unless a repair needs no help with it."""
    checked = check_lines(read_unrecorded_costs(path), entries)
    if number > len(checked):
        raise RefusedError(f"{unrecorded_path(path)} has no line {number}")
    line = checked[number - 1]
    if line.action is Action.ARCHIVE:
        raise RefusedError(f"{ARCHIVE_THE_FILE}. {line}")
    if line.action is not Action.ASK:
        raise RefusedError(f"a repair needs no help with this. {line}")
    return line


def _plan_settle(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    entries = _entries(ledger)
    line = None
    if options.line is not None:
        checked = _line_for_a_human(path, entries, options.line)
        line = checked.saved.line
        lines.append(str(checked))
        cost = checked.saved.cost
        if cost is not None and options.call not in (None, cost.call_id):
            raise RefusedError(f"line {line.number} is for call {cost.call_id!r}")
    elif has_unrecorded_costs(path):
        lines.append(f"If {unrecorded_path(path)} has a line for the call, name it with --line")
    open_calls = {call.call_id: call for call in ledger.open_calls()}
    if options.call is None:
        shown = [_open_call_line(call) for call in open_calls.values()]
        return Plan((*lines, *(shown or ["No call is open"])))
    settlement = _find_call(entries, Kind.SETTLEMENT, options.call)
    if settlement is not None:
        return _correction(lines, ledger, today, entries, settlement, options, line)
    open_call = open_calls.get(options.call)
    if open_call is None:
        raise RefusedError(
            f"the ledger has no call {options.call!r}; "
            + (
                f"if no call fits the line, {ARCHIVE_THE_FILE}"
                if line
                else "if a restore left it out, include its cost in opening-spend for this month,"
                " or enter it with other-cost for an earlier one"
            )
        )
    lines.append(_open_call_line(open_call))
    if not is_complete(options):
        return Plan(tuple(lines))
    amount = options.amount_usd
    if amount > open_call.reserved_micro_usd:
        lines.append(
            "WARNING: the limits will count this whole amount even if you correct it later, so"
            " check it now"
        )
    lines += [
        f"New settlement of call {options.call!r}: {usd(amount)}, because {options.reason!r}",
        *month_lines({open_call.reserved_at[:7]: amount}),
        *_block_line(ledger, options.call, amount),
        *_opening_spend_warning(
            entries, options.call, open_call.reserved_micro_usd - amount, today
        ),
    ]
    return Plan(
        tuple(lines),
        lambda writer: writer.settle(options.call, amount, line=line, reason=options.reason),
    )


@dataclass(frozen=True)
class RepairPlan:
    """What the human confirms and the lines to settle, or why it cannot settle them."""

    lines: tuple[str, ...]
    to_settle: tuple[tuple[UnrecordedLine, UnrecordedCost], ...]
    refusal: str | None


def plan_repair(path: Path, ledger: Ledger, today: str) -> RepairPlan:
    file = unrecorded_path(path)
    if not has_unrecorded_costs(path):
        raise RefusedError(f"there is no {file}; use settle for a call without a line in it")
    checked = check_lines(read_unrecorded_costs(path), ledger.entries())
    to_settle = [
        (line.saved.line, line.saved.cost)
        for line in checked
        if line.action is Action.SETTLE and line.saved.cost
    ]
    lines = [
        *describe(path, ledger, today),
        f"Unrecorded costs: {file}, with {len(checked)} lines",
        *map(str, checked),
    ]
    for action, remedy in (
        (Action.ARCHIVE, f"{ARCHIVE_THE_FILE}, because the ledger lacks the calls of these lines"),
        (Action.ASK, "first use settle with --line for each of these lines"),
    ):
        numbers = [str(line.saved.line.number) for line in checked if line.action is action]
        if numbers:
            refusal = f"nothing was written; {remedy}: {', '.join(numbers)}"
            return RepairPlan(tuple(lines), (), refusal)
    for _, cost in to_settle:
        lines += _block_line(ledger, cost.call_id, cost.micro_usd)
    saved = {cost.call_id for _, cost in to_settle}
    not_saved = [_open_call_line(call) for call in ledger.open_calls() if call.call_id not in saved]
    if not_saved:
        lines += [
            "WARNING: no line settles these calls, so the next run settles them at their"
            " reservations. If one cost more, use settle first:",
            *not_saved,
        ]
    lines.append(f"New settlements: {len(to_settle)}. Then the file is removed.")
    return RepairPlan(tuple(lines), tuple(to_settle), None)


def is_complete(options: argparse.Namespace) -> bool:
    """Whether every option the command needs to write is given."""
    return all(getattr(options, name) is not None for name in COMMANDS[options.command].options)


COMMANDS = {
    "opening-spend": Command(("month_total_usd", "day_total_usd"), _plan_opening_spend),
    "resume": Command(("reason",), partial(_plan_control, Writer.resume)),
    "block": Command(("reason",), partial(_plan_control, Writer.block), needs_run_lock=False),
    "lift": Command(("reason",), partial(_plan_control, Writer.lift)),
    "other-cost": Command(
        ("amount_usd", "month", "reason"), _plan_other_cost, needs_run_lock=False
    ),
    "income": Command(("amount_usd", "month", "reason"), _plan_income, needs_run_lock=False),
    "refund": Command(("original", "amount_usd", "reason"), _plan_refund, needs_run_lock=False),
    "credit-purchase": Command(
        ("amount_usd", "reason"), _plan_credit_purchase, needs_run_lock=False
    ),
    "correct": Command(
        ("original", "amount_usd", "reason"), _plan_correction, needs_run_lock=False
    ),
    "settle": Command(("call", "amount_usd", "reason"), _plan_settle),
}
