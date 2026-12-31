"""Backing up a ledger, and putting a new, empty, or restored one at its final name."""

import argparse
import os
from dataclasses import dataclass
from pathlib import Path

from freelunch.admin.console import (
    CHANGED,
    RefusedError,
    Session,
    admin_lock,
    only_shown,
    show,
)
from freelunch.admin.lost import lost_lines
from freelunch.admin.plans import control_lines
from freelunch.clock import UtcClock
from freelunch.ledger import (
    InterruptedWriteError,
    LedgerCopy,
    Mark,
    UnreadableLedgerError,
    archive_path,
    archived_files,
    archived_ledgers,
    backup_path,
    backups,
    companion_paths,
    create_ledger,
    has_unrecorded_costs,
    open_copy,
    open_ledger,
    read_copy,
    read_unrecorded_costs,
    require_ledger,
    restore_ledger,
    save_copy,
    temporary_files,
    temporary_path,
    unrecorded_path,
    utc_day,
    utc_text,
)
from freelunch.state import run_lock

STOPPED = "It is stopped and blocked. Next: "
NEXT = f"{STOPPED}opening-spend, then resume and lift."
HISTORY = (
    f"{STOPPED}re-enter the corrections it lacks of entries it has, and settle each open call whose"
    " cost you know. Then run opening-spend, and include the model costs of this month, also for a"
    " test ledger. Count each call once, at its archived cost if it has one. Then resume and lift."
    " Then enter each other cost, income, refund, and credit purchase it lacks, and what it lacks"
    " of the model costs of earlier months with other-cost, but use settle for a call that is open"
    " in it."
)
AGAIN = "run the command again, which keeps the files archived so far"
NEEDED = {"replace": ("reason",), "restore": ("source", "reason")}


def backup(path: Path, session: Session) -> str:
    require_ledger(path)
    with admin_lock(path):
        with open_ledger(path, session.clock) as ledger:
            copy = ledger.copy()
        target = backup_path(path, session.clock.now())
        save_copy(target, copy)
        result = f"Backed up to {target}: {_facts(copy)}."
        if has_unrecorded_costs(path):
            result += f" WARNING: the costs in {unrecorded_path(path)} are not in the backup."
    return result


def create(path: Path, options: argparse.Namespace, session: Session) -> str:
    today = session.today
    show(
        f"New ledger: {path.resolve()}",
        f"Mark: {options.mark or 'not given'}",
        f"UTC date: {today}",
    )
    if options.mark is None:
        raise only_shown("mark")
    session.require_terminal()
    try:
        path.parent.mkdir(exist_ok=True)
    except FileExistsError:
        raise RefusedError(f"{path.parent.resolve()} is not a folder") from None
    with admin_lock(path), run_lock(path):
        _require_unused(path)
        _show_leftovers(path)
        session.confirm()
        prepared = temporary_path(path, session.clock.now())
        written_at = create_ledger(prepared, session.clock, Mark(options.mark))
        _check_prepared(prepared, today, written_at)
        _require_unused(path)
        session.rename(prepared, path)
        warning = _flush_installed(path, session)
    return f"Created. {NEXT}{warning}"


def replace_or_restore(path: Path, options: argparse.Namespace, session: Session) -> str:
    """Archive what has the ledger's name and install a new ledger, empty or from a copy."""
    if not path.parent.is_dir():
        raise RefusedError(f"there is no folder {path.parent.resolve()}")
    needed = NEEDED[options.command]
    if any(getattr(options, name) is None for name in needed):
        show(*_inspect(path, options, session.clock, roll_back=False).lines)
        raise only_shown(*needed)
    session.require_terminal()
    with admin_lock(path), run_lock(path):
        view = _inspect(path, options, session.clock, roll_back=True)
        show(*view.lines)
        if view.mark is None:
            raise only_shown("mark")
        _show_leftovers(path)
        session.confirm()
        _install(path, options, session, view, view.mark)
        warning = _flush_installed(path, session)
    done = "Replaced" if view.source is None else "Restored"
    return f"{done}. {HISTORY}{warning}"


@dataclass(frozen=True)
class _View:
    """What the human confirms. Without a mark, the human must state it."""

    lines: tuple[str, ...]
    today: str
    mark: Mark | None
    source: LedgerCopy | None


def _inspect(path: Path, options: argparse.Namespace, clock: UtcClock, *, roll_back: bool) -> _View:
    today = utc_day(clock.now())
    existing = _files_of(path)
    if not existing:
        raise RefusedError(f"nothing has or had the name {path.resolve()}; use create")
    if has_unrecorded_costs(path):
        try:
            read_unrecorded_costs(path)
        except UnreadableLedgerError as error:
            # Once archived, it would keep opening spend from ever being entered.
            raise RefusedError(
                f"{error}; note the costs in it, move it away and keep it, then include them in"
                " opening-spend or other-cost, but use settle for a call that is open in the ledger"
            ) from error
    unknown = "unknown, so state it with --mark"
    interrupted = False
    try:
        [old_lines, old] = _old_ledger(path, clock, roll_back=roll_back)
    except InterruptedWriteError as error:  # Only showing changes nothing.
        [old_lines, old] = (f"Old ledger: {error}",), None
        unknown = "not known until the write is rolled back"
        interrupted = True
    [copies, unreadable] = _copies(path)
    name = getattr(options, "source", None)
    source = None if name is None else _source(path, name)
    lines = [f"New ledger: {path.resolve()}", f"UTC date: {today}", *old_lines]
    if options.command == "restore" and source is None:
        lines += ["It can be restored from:"] if copies else ["Nothing can be restored"]
        lines += [f"  {file.name}: {_facts(copy)}" for file, copy in copies.items()]
        lines += [f"Cannot be restored from {line}" for line in unreadable]
    if source is not None:
        lines.append(f"Restore from {name}: {_facts(source)}")
        if interrupted:
            lines.append(
                "How it differs from the old ledger is shown once the write is rolled back"
            )
        else:
            lines += _differences(source, old)
        lines += [
            f"WARNING: {file.name} has a later entry, {copy.latest_at}, and {copy.entry_count}"
            " entries, and is not compared here. If its history is the one to keep, answer no and"
            " restore from it."
            for file, copy in copies.items()
            if copy.latest_at > source.latest_at and copy != old
        ]
        if old is not None:
            with open_copy(source, clock) as restored, open_copy(old, clock) as before:
                lines += lost_lines(restored, before)
    elif options.command == "replace":
        lines.append("WARNING: the new ledger starts empty. Use restore to keep a history.")
    if old is not None and old.latest_at > (now := utc_text(clock.now())):
        lines.append(
            f"WARNING: the clock gives {now}, before the old ledger's latest entry. If the clock"
            " is wrong, correct it first, because the names of archived files tell their month."
        )
    lines += [f"To be archived: {file}" for file in _files_to_archive(path)]
    # A mark that no file can show must come from a human.
    known = old or (None if _had_ledger(path) else source)
    mark = Mark(options.mark) if options.mark else known.mark if known else None
    marks = {file.name: copy.mark for file, copy in copies.items()}
    if old is not None:
        marks["the old ledger"] = old.mark
    for file_name, other in marks.items():
        if mark is not None and other is not mark:
            raise RefusedError(f"a ledger keeps its mark, and {file_name} is {other}, not {mark}")
    lines.append(f"Mark: {mark or unknown}")
    if options.reason is not None:
        lines.append(f"New entry: {options.command}, because {options.reason!r}")
    return _View(tuple(lines), today, mark, source)


def _facts(copy: LedgerCopy) -> str:
    return (
        f"{copy.mark}, created {copy.created_at}, latest entry {copy.latest_at},"
        f" {copy.entry_count} entries"
    )


def _differences(source: LedgerCopy, old: LedgerCopy | None) -> list[str]:
    if old is None:
        return ["WARNING: there is no readable old ledger to compare this with"]
    return [
        f"WARNING: the {what} differs: {new} here, and {before} in the old ledger"
        for what, new, before in (
            ("creation time", source.created_at, old.created_at),
            ("latest entry time", source.latest_at, old.latest_at),
            ("entry count", source.entry_count, old.entry_count),
        )
        if new != before
    ]


def _had_ledger(path: Path) -> bool:
    return os.path.lexists(path) or bool(archived_ledgers(path))


def _old_ledger(
    path: Path, clock: UtcClock, *, roll_back: bool
) -> tuple[tuple[str, ...], LedgerCopy | None]:
    """What to show of the ledger the new one takes the place of, and a copy if it is readable.

    It is the one at the final name, or the latest archived one after an interrupted attempt.
    """
    if not _had_ledger(path):
        return ("Old ledger: none",), None
    file = path if os.path.lexists(path) else archived_ledgers(path)[-1]
    name = "Old ledger" if file == path else f"Old ledger, already archived as {file}"
    try:
        if file == path:
            with open_ledger(path, clock, read_only=not roll_back) as ledger:
                copy = ledger.copy()
        else:
            copy = read_copy(file)
        with open_copy(copy, clock) as ledger:
            return (f"{name}: {_facts(copy)}", *control_lines(ledger)), copy
    except InterruptedWriteError:
        raise
    except UnreadableLedgerError as error:
        return (f"Old ledger, {file}: unreadable, because {error}",), None


def _copies(path: Path) -> tuple[dict[Path, LedgerCopy], list[str]]:
    """Every readable backup and archived ledger, and why each other one cannot be a source."""
    copies, unreadable = {}, []
    for file in [*archived_ledgers(path), *backups(path)]:
        try:
            copies[file] = read_copy(file)
        except UnreadableLedgerError as error:
            unreadable.append(f"{file.name}, because {error}")
    return copies, unreadable


def _source(path: Path, name: str) -> LedgerCopy:
    for file in [*archived_ledgers(path), *backups(path)]:
        if file.name == name:
            return read_copy(file)
    raise RefusedError(
        f"{path.parent.resolve()} has no backup or archived ledger of this name: {name!r}"
    )


def _files_to_archive(path: Path) -> list[Path]:
    """In the order to move them: without the ledger, nothing can run."""
    files = [path, *companion_paths(path), unrecorded_path(path)]
    return [file for file in files if os.path.lexists(file)]


def _install(
    path: Path, options: argparse.Namespace, session: Session, view: _View, mark: Mark
) -> None:
    now = session.clock.now()
    [prepared, archive] = temporary_path(path, now), archive_path(path, now)
    _refuse_existing(
        [
            file
            for file in [*temporary_files(path), *archived_files(path)]
            if file.name.startswith((prepared.name, archive.name))
        ]
    )
    if view.source is None:
        written_at = create_ledger(prepared, session.clock, mark, reason=options.reason)
    else:
        written_at = restore_ledger(
            prepared,
            session.clock,
            view.source,
            source=options.source,
            reason=options.reason,
        )
    _check_prepared(prepared, view.today, written_at)
    _archive(path, archive, session)
    try:
        # Only a crash can have left a companion file, which SQLite would apply to the new ledger.
        _refuse_existing([path, *companion_paths(path)])
        session.rename(prepared, path)
    except (OSError, RefusedError) as error:
        raise RefusedError(f"{error}; no ledger was installed, so {AGAIN}") from error


def _check_prepared(prepared: Path, today: str, written_at: str) -> None:
    """Check a prepared ledger, now closed, before anything is moved."""
    if written_at[:10] != today:
        raise RefusedError(CHANGED)
    _refuse_existing(companion_paths(prepared))


def _flush_installed(path: Path, session: Session) -> str:
    """A warning if a power failure could still bring back what was at the final name."""
    try:
        session.flush(path.parent)
    except OSError as error:
        return (
            f" WARNING: a power failure could undo this, because {path.parent.resolve()} could not"
            f" be flushed to disk: {error}. After one, run backup to see which ledger is in place."
        )
    return ""


def _archive(path: Path, archive: Path, session: Session) -> None:
    for file in _files_to_archive(path):
        target = archive.with_name(archive.name + file.name.removeprefix(path.name))
        try:
            _refuse_existing([target])  # A move on Linux would replace it.
            session.rename(file, target)
        except (OSError, RefusedError) as error:
            raise RefusedError(f"cannot archive {file}: {error}; {AGAIN}") from error
    try:
        session.flush(path.parent)
    except OSError as error:
        raise RefusedError(
            f"the archived files may not be on disk: {error}; no ledger was installed, so {AGAIN}"
        ) from error


def _show_leftovers(path: Path) -> None:
    for leftover in temporary_files(path):
        show(f"Left from an earlier attempt, and not used: {leftover}")


def _files_of(path: Path) -> list[Path]:
    """Every file of a ledger that has or had this name. Temporary files and locks do not count."""
    return [*_files_to_archive(path), *archived_files(path), *backups(path)]


def _require_unused(path: Path) -> None:
    if existing := _files_of(path):
        raise RefusedError(
            f"these files already exist: {', '.join(map(str, existing))}; use replace or restore"
        )


def _refuse_existing(paths: list[Path]) -> None:
    existing = [str(path) for path in paths if os.path.lexists(path)]
    if existing:
        raise RefusedError(f"these files already exist: {', '.join(existing)}")
