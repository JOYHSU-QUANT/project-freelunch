"""What each command shows, asks, and writes. See docs/architecture.md for the rules."""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from freelunch.admin.inputs import parser, usd
from freelunch.clock import UtcClock
from freelunch.ledger import (
    ClockBehindError,
    Entry,
    Kind,
    Ledger,
    LedgerError,
    Mark,
    Writer,
    archived_files,
    companion_paths,
    create_ledger,
    has_unrecorded_costs,
    ledger_path,
    open_ledger,
    require_ledger,
    temporary_files,
    temporary_path,
    unrecorded_path,
    utc_day,
)
from freelunch.state import LockHeldError, hold_lock, run_lock

CHANGED = "what was shown has changed since; run the command again"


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


def on_terminal() -> bool:
    # A stream that was closed before the start is None.
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def main(
    arguments: Sequence[str],
    clock: UtcClock,
    *,
    interactive: Callable[[], bool] = on_terminal,
    ask: Callable[[str], str] = input,
    rename: Callable[[Path, Path], None] = os.rename,
) -> int:
    """Run one command and return its exit status."""
    options = parser().parse_args(arguments)
    try:
        path = ledger_path(options.ledger)
        if options.command == "create":
            result = _create(path, options, clock, interactive, ask, rename)
        elif options.command == "stop":
            result = _stop(path, options, clock)
        else:
            result = _append(path, options, clock, interactive, ask)
    except (LedgerError, LockHeldError, OSError, RefusedError) as error:
        print(f"{options.command} refused: {error}", file=sys.stderr)
        return 1
    try:
        _show(result)
    except OSError:
        # It is written, so failing to say so must not look like a refusal. Closing the output
        # drops the unsent text, which Python would otherwise try to send again at exit.
        with suppress(OSError):
            sys.stdout.close()
    return 0


def _show(*lines: str) -> None:
    # Redirected output may use an encoding that lacks a character of a path or reason.
    # Without any output, `sys.stdout` is None and `print` does nothing.
    encoding = getattr(sys.stdout, "encoding", "utf-8")
    for line in lines:
        print(line.encode(encoding, "backslashreplace").decode(encoding), flush=True)


def _admin_lock(path: Path) -> AbstractContextManager[None]:
    return hold_lock(
        path.with_name(f"{path.name}.admin-lock"),
        "another admin command is running; finish or end it, then run this one again",
    )


def _only_shown(*names: str) -> RefusedError:
    needed = " and ".join("--" + name.replace("_", "-") for name in names)
    return RefusedError(f"nothing was written, because that needs {needed}")


def _require_terminal(interactive: Callable[[], bool]) -> None:
    if not interactive():
        raise RefusedError("this command writes only from an interactive terminal")


def _confirm(ask: Callable[[str], str]) -> None:
    try:
        answer = ask("Type yes to write this: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer != "yes":
        raise RefusedError("nothing was written, because the answer was not yes")


def _create(
    path: Path,
    options: argparse.Namespace,
    clock: UtcClock,
    interactive: Callable[[], bool],
    ask: Callable[[str], str],
    rename: Callable[[Path, Path], None],
) -> str:
    today = utc_day(clock.now())
    _show(
        f"New ledger: {path.resolve()}",
        f"Mark: {options.mark or 'not given'}",
        f"UTC date: {today}",
    )
    if options.mark is None:
        raise _only_shown("mark")
    _require_terminal(interactive)
    try:
        path.parent.mkdir(exist_ok=True)
    except FileExistsError:
        raise RefusedError(f"{path.parent.resolve()} is not a folder") from None
    with _admin_lock(path), run_lock(path):
        _require_unused(path)
        for leftover in temporary_files(path):
            _show(f"Left from an earlier attempt, and not used: {leftover}")
        _confirm(ask)
        prepared = temporary_path(path, clock.now())
        if create_ledger(prepared, clock, Mark(options.mark))[:10] != today:
            raise RefusedError(CHANGED)
        _refuse_existing(companion_paths(prepared))
        _require_unused(path)
        rename(prepared, path)
    return "Created. It is stopped and blocked. Next: opening-spend, then resume and lift."


def _require_unused(path: Path) -> None:
    """Refuse a name that has a ledger or had one. Temporary files and locks do not count."""
    _refuse_existing(
        [path, *companion_paths(path), unrecorded_path(path), *archived_files(path)],
    )


def _refuse_existing(paths: list[Path]) -> None:
    existing = [str(path) for path in paths if os.path.lexists(path)]
    if existing:
        raise RefusedError(f"these files already exist: {', '.join(existing)}")


def _stop(path: Path, options: argparse.Namespace, clock: UtcClock) -> str:
    if options.reason is None:
        with open_ledger(path, clock, read_only=True) as ledger:
            _show(*_describe(path, ledger, utc_day(clock.now())))
        raise _only_shown("reason")
    # Nothing is shown first, because nothing may keep the stop from being written.
    require_ledger(path)
    try:
        with _admin_lock(path), open_ledger(path, clock) as ledger, ledger.write() as writer:
            entry = writer.stop(options.reason)
    except ClockBehindError as error:
        # No call can be reserved now either, but that ends once the clock catches up.
        raise RefusedError(
            f"no stop was recorded, because {error}; run stop again once the clock has passed that"
        ) from error
    return f"Stopped, as entry {entry} of {path.resolve()}."


def _append(
    path: Path,
    options: argparse.Namespace,
    clock: UtcClock,
    interactive: Callable[[], bool],
    ask: Callable[[str], str],
) -> str:
    command = COMMANDS[options.command]
    complete = all(getattr(options, name) is not None for name in command.options)
    if complete:
        _require_terminal(interactive)
    # Opening it for writing rolls back a write that a crash interrupted.
    with open_ledger(path, clock, read_only=not complete) as ledger:
        plan = command.plan(path, ledger, utc_day(clock.now()), options)
    _show(*plan.lines)
    if not complete:
        raise _only_shown(*command.options)
    _confirm(ask)
    with (
        _admin_lock(path),
        run_lock(path) if command.needs_run_lock else nullcontext(),
        open_ledger(path, clock) as ledger,
        ledger.write() as writer,
    ):
        current = command.plan(path, ledger, writer.now[:10], options)
        if current != plan or current.append is None:
            raise RefusedError(CHANGED)
        entry = current.append(writer)
    return f"Written as entry {entry}."


def _describe(path: Path, ledger: Ledger, today: str) -> list[str]:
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
    lines = _describe(path, ledger, today)
    reason = options.reason
    if reason is None:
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
    lines = _describe(path, ledger, today)
    lines += [
        f"Already counted this month: {usd(counted.month_micro_usd)}",
        f"Already counted today: {usd(counted.day_micro_usd)}",
    ]
    if options.month_total_usd is None or options.day_total_usd is None:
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


COMMANDS = {
    "opening-spend": Command(("month_total_usd", "day_total_usd"), _plan_opening_spend),
    "resume": Command(("reason",), partial(_plan_control, Writer.resume)),
    "block": Command(("reason",), partial(_plan_control, Writer.block), needs_run_lock=False),
    "lift": Command(("reason",), partial(_plan_control, Writer.lift)),
}
