"""What each command shows, asks, and writes. See docs/architecture.md for the rules."""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import nullcontext, suppress
from pathlib import Path

from freelunch.admin.console import (
    CHANGED,
    RefusedError,
    Session,
    admin_lock,
    admin_lock_path,
    only_shown,
    printable,
    show,
)
from freelunch.admin.inputs import parser
from freelunch.admin.install import backup, create, replace_or_restore
from freelunch.admin.plans import COMMANDS, describe, is_complete, plan_repair
from freelunch.clock import UtcClock
from freelunch.ledger import (
    ClockBehindError,
    LedgerError,
    MissingLedgerError,
    flush_folder,
    ledger_path,
    open_ledger,
    require_ledger,
    unrecorded_path,
    utc_day,
)
from freelunch.state import LockHeldError, run_lock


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
    remove: Callable[[Path], None] = os.remove,
    flush: Callable[[Path], None] = flush_folder,
) -> int:
    """Run one command and return its exit status."""
    options = parser().parse_args(arguments)
    session = Session(clock, interactive, ask, rename, remove, flush)
    try:
        path = ledger_path(options.ledger)
        if options.command == "create":
            result = create(path, options, session)
        elif options.command == "backup":
            result = backup(path, session)
        elif options.command in ("replace", "restore"):
            result = replace_or_restore(path, options, session)
        elif options.command == "stop":
            result = _stop(path, options, clock)
        elif options.command == "repair":
            result = _repair(path, session)
        else:
            result = _append(path, options, session)
    except (LedgerError, LockHeldError, OSError, RefusedError) as error:
        print(printable(f"{options.command} refused: {error}"), file=sys.stderr)
        return 1
    try:
        show(result)
    except OSError:
        # It is written, so failing to say so must not look like a refusal. Closing the output
        # drops the unsent text, which Python would otherwise try to send again at exit.
        with suppress(OSError):
            sys.stdout.close()
    return 0


def _stop(path: Path, options: argparse.Namespace, clock: UtcClock) -> str:
    if options.reason is None:
        with open_ledger(path, clock, read_only=True) as ledger:
            show(*describe(path, ledger, utc_day(clock.now())))
        raise only_shown("reason")
    # Nothing is shown first, because nothing may keep the stop from being written.
    try:
        require_ledger(path)
    except MissingLedgerError:
        if admin_lock_path(path).exists():
            with admin_lock(path):  # Says so if a create, replace, or restore is running.
                pass
        raise
    try:
        with admin_lock(path), open_ledger(path, clock) as ledger, ledger.write() as writer:
            entry = writer.stop(options.reason)
    except ClockBehindError as error:
        # No call can be reserved now either, but that ends once the clock catches up.
        raise RefusedError(
            f"no stop was recorded, because {error}; run stop again once the clock has passed that,"
            " or if the entry came from a clock that ran ahead, restore a backup from before it"
        ) from error
    return f"Stopped, as entry {entry} of {path.resolve()}."


def _append(path: Path, options: argparse.Namespace, session: Session) -> str:
    command = COMMANDS[options.command]
    complete = is_complete(options)
    if complete:
        session.require_terminal()
    # Opening it for writing rolls back a write that a crash interrupted.
    with open_ledger(path, session.clock, read_only=not complete) as ledger:
        plan = command.plan(path, ledger, session.today, options)
    show(*plan.lines)
    if not complete:
        raise only_shown(*command.options)
    if plan.refusal is not None:
        raise RefusedError(plan.refusal)
    session.confirm()
    with (
        admin_lock(path),
        run_lock(path) if command.needs_run_lock else nullcontext(),
        open_ledger(path, session.clock) as ledger,
        ledger.write() as writer,
    ):
        current = command.plan(path, ledger, writer.now[:10], options)
        if current != plan or current.append is None:
            raise RefusedError(CHANGED)
        entry = current.append(writer)
    return f"Written as entry {entry}."


def _repair(path: Path, session: Session) -> str:
    session.require_terminal()
    with open_ledger(path, session.clock) as ledger:
        plan = plan_repair(path, ledger, session.today)
    show(*plan.lines)
    if plan.refusal is not None:
        raise RefusedError(plan.refusal)
    session.confirm()
    with admin_lock(path), run_lock(path):
        with open_ledger(path, session.clock) as ledger, ledger.write() as writer:
            if plan_repair(path, ledger, writer.now[:10]) != plan:
                raise RefusedError(CHANGED)
            for line, cost in plan.to_settle:
                writer.settle(cost.call_id, cost.micro_usd, line=line, reason=cost.reason)
        # Only now that the settlements are safely written.
        file = unrecorded_path(path)
        try:
            session.remove(file)
        except OSError as error:
            raise RefusedError(
                f"every line is handled, but {file} could not be removed"
                f" ({error.strerror}); run repair again"
            ) from error
    return f"Repaired. New settlements: {len(plan.to_settle)}. {file} is removed."
