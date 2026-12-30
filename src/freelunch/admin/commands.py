"""What each command shows, asks, and writes. See docs/architecture.md for the rules."""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext, suppress
from pathlib import Path

from freelunch.admin.inputs import parser
from freelunch.admin.plans import COMMANDS, RefusedError, describe, is_complete, plan_repair
from freelunch.clock import UtcClock
from freelunch.ledger import (
    ClockBehindError,
    LedgerError,
    Mark,
    MissingLedgerError,
    archived_files,
    companion_paths,
    create_ledger,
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
) -> int:
    """Run one command and return its exit status."""
    options = parser().parse_args(arguments)
    try:
        path = ledger_path(options.ledger)
        if options.command == "create":
            result = _create(path, options, clock, interactive, ask, rename)
        elif options.command == "stop":
            result = _stop(path, options, clock)
        elif options.command == "repair":
            result = _repair(path, clock, interactive, ask, remove)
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


def _admin_lock_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.admin-lock")


def _admin_lock(path: Path) -> AbstractContextManager[None]:
    return hold_lock(
        _admin_lock_path(path),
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
            _show(*describe(path, ledger, utc_day(clock.now())))
        raise _only_shown("reason")
    # Nothing is shown first, because nothing may keep the stop from being written.
    try:
        require_ledger(path)
    except MissingLedgerError:
        if _admin_lock_path(path).exists():
            with _admin_lock(path):  # Says so if a create, replace, or restore is running.
                pass
        raise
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
    complete = is_complete(options)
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


def _repair(
    path: Path,
    clock: UtcClock,
    interactive: Callable[[], bool],
    ask: Callable[[str], str],
    remove: Callable[[Path], None],
) -> str:
    _require_terminal(interactive)
    with open_ledger(path, clock) as ledger:
        plan = plan_repair(path, ledger, utc_day(clock.now()))
    _show(*plan.lines)
    if plan.to_ask:
        numbers = ", ".join(map(str, plan.to_ask))
        raise RefusedError(
            f"nothing was written; first use settle with --line for each of these lines: {numbers}"
        )
    _confirm(ask)
    with _admin_lock(path), run_lock(path):
        with open_ledger(path, clock) as ledger, ledger.write() as writer:
            if plan_repair(path, ledger, writer.now[:10]) != plan:
                raise RefusedError(CHANGED)
            for line, cost in plan.to_settle:
                writer.settle(cost.call_id, cost.micro_usd, line=line, reason=cost.reason)
        # Only now that the settlements are safely written.
        file = unrecorded_path(path)
        try:
            remove(file)
        except OSError as error:
            raise RefusedError(
                f"every line is in the ledger, but {file} could not be removed"
                f" ({error.strerror}); run repair again"
            ) from error
    return f"Repaired. New settlements: {len(plan.to_settle)}. {file} is removed."
