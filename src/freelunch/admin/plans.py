"""What each command that adds an entry to an existing ledger shows and writes after a `yes`."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from freelunch.admin.inputs import months_through, usd
from freelunch.ledger import (
    Entry,
    Kind,
    Ledger,
    Writer,
    archived_files,
    check_cost_months,
    check_received_month,
    has_unrecorded_costs,
    split_evenly,
    unrecorded_path,
)


class RefusedError(Exception):
    """The command wrote nothing, or not what it was asked to."""


@dataclass(frozen=True)
class Plan:
    """What the human confirms. The lines must show every value that `append` writes.

    So two plans with the same lines are equal. Without `append`, there is nothing to confirm.
    """

    lines: tuple[str, ...]
    append: Callable[[Writer], int] | None = field(default=None, compare=False)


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
        *_control_lines("Stop", ledger.active(Kind.STOP)),
        *_control_lines("Block", ledger.active(Kind.BLOCK)),
    ]


def _control_lines(name: str, active: list[Entry]) -> list[str]:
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
            f"the unrecorded costs in {unrecorded_path(path)} must be repaired first"
        )
    archived = archived_files(path)
    if archived:
        names = ", ".join(str(file) for file in archived)
        raise RefusedError(f"the costs in archived files cannot be added yet: {names}")
    counted = ledger.counted_for_opening_spend(today)
    lines = describe(path, ledger, today)
    lines += [
        f"Already counted this month: {usd(counted.month_micro_usd)}",
        f"Already counted today: {usd(counted.day_micro_usd)}",
    ]
    if not is_complete(options):
        return Plan(tuple(lines))
    month_missing = options.month_total_usd - counted.month_micro_usd
    day_missing = options.day_total_usd - counted.day_micro_usd
    day = max(day_missing, 0)
    month = max(month_missing, day)
    lines += [
        _amount_line("month", options.month_total_usd, month_missing, month),
        _amount_line("day", options.day_total_usd, day_missing, day),
    ]
    return Plan(tuple(lines), lambda writer: writer.opening_spend(month, day))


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
        *_month_lines(months or {}),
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


def _month_lines(months: dict[str, int]) -> list[str]:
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


def _totals(entries: list[Entry]) -> dict[int, int]:
    """What each entry with an amount counts for with its corrections, by its ID."""
    totals: dict[int, int] = {}
    for entry in entries:
        if entry.amount_micro_usd is not None:
            counted_in = entry.original_id if entry.kind is Kind.CORRECTION else None
            entry_id = counted_in or entry.id
            totals[entry_id] = totals.get(entry_id, 0) + entry.amount_micro_usd
    return totals


def _entry_line(entry: Entry, total: int) -> str:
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
    totals = _totals(entries)
    choices = [_entry_line(entry, totals[entry.id]) for entry in entries if entry.kind in kinds]
    return ["Entries to choose from:", *choices] if choices else ["No entries to choose from"]


def _plan_refund(path: Path, ledger: Ledger, today: str, options: argparse.Namespace) -> Plan:
    lines = describe(path, ledger, today)
    entries = _entries(ledger)
    if options.original is None:
        return Plan((*lines, *_choices(entries, REFUNDABLE)))
    original = _original(entries, options.original, REFUNDABLE, "refunded")
    counted = ledger.counted_months(original.id)
    lines += [_entry_line(original, sum(counted.values())), *_month_lines(counted)]
    earlier = []
    for refund in _refunds(entries, original.id):
        earlier.append(ledger.counted_months(refund.id))
        lines.append(f"Earlier refund: {_entry_line(refund, sum(earlier[-1].values()))}")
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
    counted = ledger.counted_months(original.id)
    total = sum(counted.values())
    lines += [_entry_line(original, total), *_month_lines(counted)]
    if not is_complete(options):
        return Plan(tuple(lines))
    amount = options.amount_usd
    difference = amount - total
    if difference == 0:
        raise RefusedError(f"entry {original.id} already counts as {usd(amount)}")
    if amount and original.conversion is not None and options.conversion is None:
        raise RefusedError(
            f"entry {original.id} was converted from another currency, so the correct amount"
            " needs --conversion as well"
        )
    changes = ledger.correction_months(original.id, amount)
    corrected = {month: counted[month] + changes[month] for month in counted}
    refunded_id = original.original_id or original.id
    [refunded, *refunds] = [
        corrected if entry_id == original.id else ledger.counted_months(entry_id)
        for entry_id in (refunded_id, *(refund.id for refund in _refunds(entries, refunded_id)))
    ]
    reserved = ledger.overrun_reservation(original.call_id, amount)
    lines += [
        f"New correction of entry {original.id}: {usd(difference)}, which makes it {usd(amount)},"
        f" because {options.reason!r}",
        _conversion_line(options, original),
        *_month_lines(changes),
        *_refund_warnings(refunded, refunds),
    ]
    if reserved is not None:
        lines.append(f"New block: the call would cost {usd(amount)} with {usd(reserved)} reserved")
    return Plan(
        tuple(lines),
        lambda writer: writer.correct(
            original.id, amount, reason=options.reason, conversion=options.conversion
        ),
    )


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
}
