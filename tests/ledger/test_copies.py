"""Copies of a ledger: reading, saving, and restoring them."""

import dataclasses
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from freelunch.ledger import (
    ClockBehindError,
    Entry,
    InterruptedWriteError,
    InvalidLedgerNameError,
    Kind,
    Ledger,
    LedgerCopy,
    LedgerExistsError,
    LedgerWriteError,
    Mark,
    MissingLedgerError,
    RejectedEntryError,
    UnreadableLedgerError,
    archived_at,
    archived_costs,
    archived_ledgers,
    backups,
    flush_folder,
    open_copy,
    open_ledger,
    read_copy,
    restore_ledger,
    save_copy,
    unmatched_archives,
)
from freelunch.ledger.files import holds_a_write
from freelunch.ledger.paths import journals_of
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import crash_during_a_write, dangling_link, entries, raw
from tests.worker import CRASH, exit_code, start_worker

LATER = "2026-12-25T00:00:00.000000Z"
FIRST = "20261201T000000000000Z"
SECOND = "20261202T000000000000Z"


@pytest.fixture
def backup(path: Path) -> Path:
    return path.with_name(f"main.db.backup-{FIRST}")


@pytest.fixture
def prepared(path: Path) -> Path:
    return path.with_name(f"main.db.tmp-{SECOND}")


def _files(path: Path) -> list[str]:
    return sorted(file.name for file in path.parent.iterdir())


# Copying


def test_a_copy_holds_what_identifies_the_ledger(ledger: Ledger, clock: ControlledClock) -> None:
    clock.set(LATER)
    with ledger.write() as writer:
        writer.reserve("a", 5)
    copy = ledger.copy()
    assert (copy.mark, copy.created_at, copy.latest_at) == (Mark.TEST, START, LATER)
    assert copy.entry_count == 4
    assert "content" not in repr(copy)


def test_a_copy_leaves_out_a_write_in_progress(
    ledger: Ledger, path: Path, clock: ControlledClock
) -> None:
    with open_ledger(path, clock) as other, other.write() as writer:
        writer.stop("not committed yet")
        assert ledger.copy().entry_count == 3
    assert ledger.copy().entry_count == 4


def test_a_saved_copy_is_the_whole_ledger(ledger: Ledger, path: Path, backup: Path) -> None:
    copy = ledger.copy()
    save_copy(backup, copy)
    assert backup.read_bytes() == path.read_bytes()
    assert read_copy(backup) == copy
    assert _files(path) == ["main.db", backup.name]


def test_a_copy_is_flushed_to_disk_by_default(ledger: Ledger, backup: Path) -> None:
    flushed = []
    save_copy(backup, ledger.copy(), sync=lambda file: flushed.append(os.fstat(file).st_ino))
    folder = [backup.parent.stat().st_ino] if os.name == "posix" else []
    assert flushed == [backup.stat().st_ino, *folder]
    assert (save_copy.__kwdefaults__ or {})["sync"] is os.fsync


def test_a_folder_is_flushed_where_the_system_needs_it(tmp_path: Path) -> None:
    flushed: list[int] = []
    flush_folder(tmp_path, sync=lambda file: flushed.append(os.fstat(file).st_ino))
    assert flushed == ([tmp_path.stat().st_ino] if os.name == "posix" else [])
    assert (flush_folder.__defaults__ or ()) == (os.fsync,)


def test_a_copy_that_cannot_be_flushed_is_an_error(ledger: Ledger, backup: Path) -> None:
    def fail(file: int) -> None:
        raise OSError(28, "disk full")

    with pytest.raises(LedgerWriteError, match="cannot save .*disk full"):
        save_copy(backup, ledger.copy(), sync=fail)


def test_a_saved_copy_that_reads_differently_is_an_error(ledger: Ledger, backup: Path) -> None:
    # What the file holds is right, but not what it is said to hold.
    copy = dataclasses.replace(ledger.copy(), entry_count=99)
    with pytest.raises(LedgerWriteError, match="differs from what was written"):
        save_copy(backup, copy)


def test_a_copy_never_overwrites_a_file(ledger: Ledger, backup: Path) -> None:
    backup.write_bytes(b"earlier")
    with pytest.raises(LedgerExistsError):
        save_copy(backup, ledger.copy())
    assert backup.read_bytes() == b"earlier"


@pytest.mark.parametrize(
    "name",
    [
        "main.db",
        "main.backup-20261201T000000000000Z",
        "main.db.tmp-20261201T000000000000Z",
        "main.db.backup-20261201",
        "main.db.backup-20261201T000000000000Z-journal",
        "main.db.archive-20261201T000000000000Z.unrecorded",
    ],
)
def test_only_a_backup_or_archived_ledger_is_saved_or_read_as_a_copy(
    ledger: Ledger, path: Path, name: str
) -> None:
    file = path.with_name(name)
    with pytest.raises(InvalidLedgerNameError):
        save_copy(file, ledger.copy())
    with pytest.raises(InvalidLedgerNameError):
        read_copy(file)


# Reading


def test_an_archived_ledger_is_read_without_changing_it(path: Path) -> None:
    archived = path.with_name(f"main.db.archive-{FIRST}")
    path.rename(archived)
    before = archived.read_bytes()
    assert read_copy(archived).entry_count == 3
    assert archived.read_bytes() == before
    assert _files(archived) == [archived.name]


def test_a_missing_copy_is_missing(backup: Path) -> None:
    with pytest.raises(MissingLedgerError):
        read_copy(backup)


def test_a_damaged_copy_is_unreadable(ledger: Ledger, backup: Path) -> None:
    save_copy(backup, ledger.copy())
    backup.write_bytes(backup.read_bytes()[:-4096])
    with pytest.raises(UnreadableLedgerError):
        read_copy(backup)


def test_a_copy_of_another_schema_version_is_unreadable(path: Path, backup: Path) -> None:
    with raw(path) as connection:
        connection.execute("DROP TRIGGER metadata_no_update")
        connection.execute("UPDATE metadata SET schema_version = 2")
    path.rename(backup)
    with pytest.raises(UnreadableLedgerError, match="schema version is 2, not 1"):
        read_copy(backup)


def _write_journal(path: Path) -> None:
    path.write_bytes(b"\xd9 an interrupted write")


@pytest.mark.parametrize("leave", [_write_journal, dangling_link])
def test_a_copy_with_the_journal_of_an_interrupted_write_is_unreadable(
    ledger: Ledger, backup: Path, leave: Callable[[Path], None]
) -> None:
    save_copy(backup, ledger.copy())
    leave(backup.with_name(f"{backup.name}-journal"))
    with pytest.raises(UnreadableLedgerError, match="may be incomplete"):
        read_copy(backup)


@pytest.mark.parametrize("content", [b"", bytes(512)])
def test_a_journal_from_before_the_ledger_changed_does_not_matter(
    ledger: Ledger, backup: Path, content: bytes
) -> None:
    copy = ledger.copy()
    save_copy(backup, copy)
    journal = backup.with_name(f"{backup.name}-journal")
    journal.write_bytes(content)
    assert read_copy(backup) == copy
    assert journal.read_bytes() == content


def test_a_journal_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(UnreadableLedgerError, match="cannot read .*journal"):
        holds_a_write(tmp_path / "main.db-journal")


def test_only_an_interrupted_write_is_reported_as_one(path: Path, clock: ControlledClock) -> None:
    assert exit_code(start_worker(crash_during_a_write, str(path), START)) == CRASH
    with pytest.raises(InterruptedWriteError):
        open_ledger(path, clock, read_only=True)
    open_ledger(path, clock).close()
    path.write_bytes(b"")
    with pytest.raises(UnreadableLedgerError) as raised:
        open_ledger(path, clock, read_only=True)
    assert not isinstance(raised.value, InterruptedWriteError)


def test_a_copy_opened_in_memory_cannot_be_written(ledger: Ledger, clock: ControlledClock) -> None:
    with open_copy(ledger.copy(), clock) as copy:
        assert copy.entries() == ledger.entries()
        with pytest.raises(LedgerWriteError, match="readonly"), copy.write() as writer:
            writer.stop("s")


def test_a_failed_copy_leaves_no_transaction_open(path: Path, clock: ControlledClock) -> None:
    class FailingConnection(sqlite3.Connection):
        fail = False

        def serialize(self, *, name: str = "main") -> bytes:
            if self.fail:
                raise sqlite3.OperationalError("out of memory")
            return super().serialize(name=name)

    with open_ledger(path, clock, connection_type=FailingConnection) as ledger:
        FailingConnection.fail = True
        with pytest.raises(UnreadableLedgerError, match="out of memory"):
            ledger.copy()
        with ledger.write() as writer:
            writer.stop("s")


# Restoring


def test_a_restored_ledger_keeps_its_history_and_starts_stopped_and_blocked(
    ledger: Ledger, path: Path, prepared: Path, clock: ControlledClock
) -> None:
    with ledger.write() as writer:
        writer.opening_spend(5, 5)
        writer.resume("checked")
        writer.lift("checked")
    before = ledger.entries()
    clock.set(LATER)
    time = restore_ledger(prepared, clock, ledger.copy(), source="the copy", reason="lost disk")
    assert time == LATER
    after = entries_of(prepared, clock)
    assert after[:-3] == before
    assert after[-3:] == [
        Entry(7, Kind.RESTORE, LATER, reason="lost disk"),
        Entry(8, Kind.STOP, LATER, reason="restored from the copy"),
        Entry(9, Kind.BLOCK, LATER, reason="restored from the copy"),
    ]
    assert ledger.entries() == before


def entries_of(prepared: Path, clock: ControlledClock) -> list[Entry]:
    """The entries of a prepared ledger, once it has a name that can be opened."""
    final = prepared.with_name("restored.db")
    prepared.rename(final)
    return entries(final, clock)


def test_opening_spend_from_before_a_restore_does_not_allow_resume_or_lift(
    ledger: Ledger, prepared: Path, clock: ControlledClock
) -> None:
    with ledger.write() as writer:
        writer.opening_spend(5, 5)
    restore_ledger(prepared, clock, ledger.copy(), source="copy", reason="lost disk")
    final = prepared.with_name("restored.db")
    prepared.rename(final)
    with open_ledger(final, clock) as restored:
        for clear in ("resume", "lift"):
            with pytest.raises(RejectedEntryError, match="need opening spend after"):
                with restored.write() as writer:
                    getattr(writer, clear)("checked")
        with restored.write() as writer:
            writer.opening_spend(0, 0)
            writer.resume("checked")
            writer.lift("checked")


def test_a_copy_from_the_future_cannot_be_restored(
    ledger: Ledger, prepared: Path, clock: ControlledClock
) -> None:
    copy = ledger.copy()
    clock.advance(seconds=-1)
    with pytest.raises(ClockBehindError):
        restore_ledger(prepared, clock, copy, source="copy", reason="lost disk")


def test_a_restore_never_overwrites_a_file(
    ledger: Ledger, prepared: Path, clock: ControlledClock
) -> None:
    prepared.write_bytes(b"earlier")
    with pytest.raises(LedgerExistsError):
        restore_ledger(prepared, clock, ledger.copy(), source="copy", reason="lost disk")
    assert prepared.read_bytes() == b"earlier"


def test_a_restore_needs_a_new_ledger_name(
    ledger: Ledger, backup: Path, clock: ControlledClock
) -> None:
    with pytest.raises(InvalidLedgerNameError):
        restore_ledger(backup, clock, ledger.copy(), source="copy", reason="lost disk")


def test_a_restore_never_prepares_a_ledger_under_its_final_name(
    ledger: Ledger, path: Path, clock: ControlledClock
) -> None:
    final = path.with_name("other.db")
    with pytest.raises(InvalidLedgerNameError, match="not a temporary name"):
        restore_ledger(final, clock, ledger.copy(), source="copy", reason="lost disk")
    assert not final.exists()


def test_a_copy_that_was_changed_into_something_else_cannot_be_restored(
    prepared: Path, clock: ControlledClock
) -> None:
    copy = LedgerCopy(b"not a database" * 100, Mark.TEST, START, START, 3)
    with pytest.raises(LedgerWriteError):
        restore_ledger(prepared, clock, copy, source="copy", reason="lost disk")


# Names


def test_archived_files_and_backups_are_told_apart(tmp_path: Path) -> None:
    path = tmp_path / "main.db"
    first, second = f"main.db.archive-{FIRST}", f"main.db.archive-{SECOND}"
    names = [
        first,
        f"{first}-wal",
        f"{first}.unrecorded",
        f"{second}-journal",
        f"{second}.unrecorded",
        "main.db.archive-old",
        f"main.db.backup-{FIRST}",
        "main.db.backup-old",
        f"main2.db.backup-{FIRST}",
        f"main2.db.archive-{FIRST}",
    ]
    for name in names:
        (tmp_path / name).touch()

    def found(files: list[Path]) -> list[str]:
        return [file.name for file in files]

    assert found(archived_ledgers(path)) == [first]
    assert found(backups(path)) == [f"main.db.backup-{FIRST}"]
    assert found(archived_costs(path)) == [first, second]
    assert found(unmatched_archives(path)) == [f"{second}-journal", "main.db.archive-old"]


A = f"main.db.archive-{FIRST}"
B = f"main.db.archive-{SECOND}"
C = "main.db.archive-20270101T000000000000Z"
FINAL = "main.db-journal"


@pytest.mark.parametrize(
    ("names", "needed"),
    [
        ([A, f"{A}-journal", B], {A: [f"{A}-journal"]}),
        ([A, B, FINAL], {B: [FINAL]}),  # Its ledger was the last one archived.
        ([A, B, FINAL, "main.db"], {}),  # It belongs to the ledger beside it.
        ([A, f"{B}-journal", C], {A: [f"{B}-journal"]}),
        ([f"{A}-journal", B, C], {}),  # No ledger was archived before it.
        ([A, f"{B}-wal", f"{B}.unrecorded"], {}),
    ],
)
def test_a_journal_belongs_to_the_ledger_archived_just_before_it(
    tmp_path: Path, names: list[str], needed: dict[str, list[str]]
) -> None:
    backup = f"main.db.backup-{SECOND}"
    for name in [*names, backup]:
        (tmp_path / name).touch()
    found = {
        name: [file.name for file in journals_of(tmp_path / name)] for name in (A, B, C, backup)
    }
    assert {name: files for name, files in found.items() if files and name in names} == needed
    assert found[backup] == []


@pytest.mark.parametrize(
    ("name", "time"),
    [
        (f"main.db.archive-{FIRST}.unrecorded", "2026-12-01T00:00:00.000000Z"),
        ("main.db.archive-old.unrecorded", None),
    ],
)
def test_the_time_of_an_archive_is_in_its_name(name: str, time: str | None) -> None:
    assert archived_at(Path(name)) == time
