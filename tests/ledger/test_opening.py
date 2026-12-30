"""Creating and opening a ledger, and everything that makes one unreadable."""

import errno
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from freelunch.ledger import (
    InvalidLedgerNameError,
    Kind,
    Ledger,
    LedgerBusyError,
    LedgerExistsError,
    LedgerWriteError,
    Mark,
    MarkMismatchError,
    MissingLedgerError,
    RejectedEntryError,
    UnreadableLedgerError,
    archived_files,
    create_ledger,
    ledger_path,
    open_ledger,
    open_ledger_for_model,
    temporary_files,
    temporary_path,
)
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import change_protected, crash_during_a_write, raw
from tests.worker import CRASH, exit_code, start_worker


@pytest.mark.parametrize("name", ["a", "0", "main-2_b", "a" * 64, "console", "com10"])
def test_a_valid_name_gives_a_path_in_the_data_folder(name: str) -> None:
    assert ledger_path(name) == Path("data") / f"{name}.db"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "A",
        "a" * 65,
        "-a",
        "_a",
        "a.b",
        "a/b",
        "../a",
        "a\n",
        "é",
        "con",
        "prn",
        "aux",
        "nul",
        "com0",
        "com9",
        "lpt0",
        "lpt9",
    ],
)
def test_an_invalid_name_is_rejected(name: str) -> None:
    with pytest.raises(InvalidLedgerNameError):
        ledger_path(name)


@pytest.mark.parametrize("name", ["main", "main.sqlite", "main.db.tmp", "Main.db", ".db"])
def test_an_invalid_file_name_is_neither_created_nor_opened(
    tmp_path: Path, clock: ControlledClock, name: str
) -> None:
    with pytest.raises(InvalidLedgerNameError):
        create_ledger(tmp_path / name, clock, Mark.TEST)
    assert list(tmp_path.iterdir()) == []
    (tmp_path / name).touch()
    with pytest.raises(InvalidLedgerNameError):
        open_ledger(tmp_path / name, clock)


@pytest.mark.parametrize("mark", Mark)
def test_a_new_ledger_keeps_its_mark_and_starts_stopped_and_blocked(
    tmp_path: Path, clock: ControlledClock, mark: Mark
) -> None:
    path = tmp_path / "new.db"
    create_ledger(path, clock, mark)
    assert [file.name for file in tmp_path.iterdir()] == ["new.db"]
    with open_ledger(path, clock) as ledger:
        assert ledger.mark is mark
        entries = ledger.entries()
    assert [entry.kind for entry in entries] == [Kind.CREATE, Kind.STOP, Kind.BLOCK]
    assert {entry.written_at for entry in entries} == {START}


def test_creating_over_an_existing_file_is_refused(path: Path, clock: ControlledClock) -> None:
    before = path.read_bytes()
    with pytest.raises(LedgerExistsError):
        create_ledger(path, clock, Mark.TEST)
    assert path.read_bytes() == before


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_creating_beside_a_file_left_from_another_ledger_is_refused(
    tmp_path: Path, clock: ControlledClock, suffix: str
) -> None:
    left = tmp_path / f"new.db{suffix}"
    left.write_bytes(b"needed to recover the lost ledger")
    with pytest.raises(LedgerExistsError, match="left from another ledger"):
        create_ledger(tmp_path / "new.db", clock, Mark.TEST)
    assert list(tmp_path.iterdir()) == [left]
    assert left.read_bytes() == b"needed to recover the lost ledger"


def test_creating_in_a_missing_folder_is_refused(tmp_path: Path, clock: ControlledClock) -> None:
    with pytest.raises(LedgerWriteError, match="cannot create"):
        create_ledger(tmp_path / "missing" / "new.db", clock, Mark.TEST)
    assert list(tmp_path.iterdir()) == []


def test_a_ledger_can_be_prepared_under_its_temporary_name(
    tmp_path: Path, clock: ControlledClock
) -> None:
    prepared = temporary_path(tmp_path / "main.db", clock.now())
    assert prepared == tmp_path / "main.db.tmp-20261224T031500123456Z"
    create_ledger(prepared, clock, Mark.TEST)
    with pytest.raises(InvalidLedgerNameError):
        open_ledger(prepared, clock)
    prepared.rename(tmp_path / "main.db")
    with open_ledger(tmp_path / "main.db", clock) as ledger:
        assert len(ledger.entries()) == 3


@pytest.mark.parametrize(
    "name", ["main.db.tmp-", "main.db.tmp-1", "Main.db.tmp-20261224T031500123456Z"]
)
def test_an_invalid_temporary_name_is_refused(
    tmp_path: Path, clock: ControlledClock, name: str
) -> None:
    with pytest.raises(InvalidLedgerNameError):
        create_ledger(tmp_path / name, clock, Mark.TEST)
    assert list(tmp_path.iterdir()) == []


def test_only_files_of_the_same_ledger_are_listed(tmp_path: Path) -> None:
    ledger = tmp_path / "main.db"
    names = [
        "main.db.archive-20261224T031500123456Z",
        "main.db.archive-20261224T031500123456Z.unrecorded",
        "main.db.tmp-20261224T031500123456Z",
    ]
    for name in [*names, "main.db", "main.db.lock", "main2.db.tmp-1", "a-main.db.archive-1"]:
        (tmp_path / name).touch()
    assert [file.name for file in archived_files(ledger)] == names[:2]
    assert [file.name for file in temporary_files(ledger)] == names[2:]


def test_a_folder_that_cannot_be_listed_is_not_reported_as_empty(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        archived_files(tmp_path / "missing" / "main.db")


def test_creating_with_an_unknown_mark_is_rejected(tmp_path: Path, clock: ControlledClock) -> None:
    with pytest.raises(RejectedEntryError, match="CHECK"):
        create_ledger(tmp_path / "new.db", clock, "other")  # type: ignore[arg-type]


def test_an_interrupted_creation_leaves_an_unreadable_file(tmp_path: Path) -> None:
    class BrokenClock(ControlledClock):
        def now(self) -> datetime:
            raise OSError("no time")

    path = tmp_path / "new.db"
    with pytest.raises(OSError, match="no time"):
        create_ledger(path, BrokenClock(), Mark.TEST)
    with pytest.raises(UnreadableLedgerError):
        open_ledger(path, ControlledClock())


def test_a_missing_ledger_is_unreadable_and_not_created(
    tmp_path: Path, clock: ControlledClock
) -> None:
    path = tmp_path / "missing.db"
    with pytest.raises(MissingLedgerError, match="missing.db"):
        open_ledger(path, clock)
    assert issubclass(MissingLedgerError, UnreadableLedgerError)
    assert list(tmp_path.iterdir()) == []


def test_a_ledger_that_cannot_be_looked_up_is_not_reported_as_missing(
    path: Path, clock: ControlledClock
) -> None:
    class DeniedPath(type(path)):  # type: ignore[misc]
        def is_file(self) -> bool:
            raise PermissionError(13, "Permission denied")

    with pytest.raises(UnreadableLedgerError, match="Permission denied") as error:
        open_ledger(DeniedPath(path), clock)
    assert not isinstance(error.value, MissingLedgerError)


def test_using_a_closed_ledger_is_not_reported_as_damage(
    path: Path, clock: ControlledClock
) -> None:
    ledger = open_ledger(path, clock)
    ledger.close()
    with pytest.raises(sqlite3.ProgrammingError):
        ledger.entries()


@dataclass(frozen=True)
class StandInModel:
    """A model configuration with no client behind it, so no real API can be called."""

    real_provider: bool


@pytest.mark.parametrize(
    ("mark", "model"),
    [(Mark.TEST, StandInModel(real_provider=True)), (Mark.LIVE, StandInModel(real_provider=False))],
)
def test_a_model_cannot_use_a_ledger_with_the_other_mark(
    tmp_path: Path, clock: ControlledClock, mark: Mark, model: StandInModel
) -> None:
    path = tmp_path / "new.db"
    create_ledger(path, clock, mark)
    with pytest.raises(MarkMismatchError):
        open_ledger_for_model(path, clock, real_provider=model.real_provider)


@pytest.mark.parametrize("mark", Mark)
def test_a_model_can_use_a_ledger_with_its_own_mark(
    tmp_path: Path, clock: ControlledClock, mark: Mark
) -> None:
    path = tmp_path / "new.db"
    create_ledger(path, clock, mark)
    with open_ledger_for_model(path, clock, real_provider=mark is Mark.LIVE) as ledger:
        assert ledger.mark is mark
        with ledger.write() as writer:
            writer.reserve("a", 1)


@pytest.mark.parametrize("refusal", [MarkMismatchError, UnreadableLedgerError])
def test_a_refused_ledger_is_closed(
    path: Path, clock: ControlledClock, refusal: type[Exception]
) -> None:
    connections = []

    class RecordedConnection(sqlite3.Connection):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            connections.append(self)

    if refusal is UnreadableLedgerError:
        with raw(path) as connection:
            connection.execute("CREATE TABLE extra (x)")
    with pytest.raises(refusal):
        open_ledger_for_model(path, clock, real_provider=True, connection_type=RecordedConnection)
    [connection] = connections
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_the_mark_of_an_open_ledger_cannot_be_changed(ledger: Ledger) -> None:
    with pytest.raises(AttributeError):
        ledger.mark = Mark.LIVE  # type: ignore[misc]


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE metadata SET schema_version = 0", "schema version is 0"),
        ("UPDATE metadata SET schema_version = 2", "schema version is 2"),
        ("ALTER TABLE metadata DROP COLUMN schema_version", "no such column"),
        ("INSERT INTO metadata VALUES ('test', 1)", "2 metadata rows"),
        ("DELETE FROM metadata", "0 metadata rows"),
        ("UPDATE metadata SET mark = 'other'", "mark is 'other'"),
        ("ALTER TABLE metadata RENAME COLUMN mark TO other", "no such column"),
    ],
)
def test_wrong_metadata_makes_the_ledger_unreadable(
    path: Path, clock: ControlledClock, statement: str, message: str
) -> None:
    with raw(path) as connection:
        change_protected(connection, "metadata", statement)
    with pytest.raises(UnreadableLedgerError, match=message):
        open_ledger(path, clock)


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TRIGGER entries_no_update",
        "DROP TABLE entry_months",
        "CREATE TABLE extra (x)",
        "CREATE INDEX extra ON entries (kind)",
        "DROP INDEX entries_call",
        "CREATE VIEW extra AS SELECT 1",
        "ALTER TABLE entries ADD COLUMN extra TEXT",
        "DROP TRIGGER entries_no_delete;"
        "CREATE TRIGGER entries_no_delete BEFORE DELETE ON entries BEGIN SELECT 1; END",
    ],
)
def test_a_changed_missing_or_extra_schema_entry_makes_the_ledger_unreadable(
    path: Path, clock: ControlledClock, statement: str
) -> None:
    with raw(path) as connection:
        connection.executescript(statement)
    with pytest.raises(UnreadableLedgerError, match="schema differs"):
        open_ledger(path, clock)


def test_text_from_the_file_is_escaped_in_the_error(path: Path, clock: ControlledClock) -> None:
    with raw(path) as connection:
        connection.executescript(
            "DROP TABLE metadata; CREATE TABLE metadata (mark, schema_version);"
            "INSERT INTO metadata VALUES ('test', char(27) || '[2J')"
        )
    with pytest.raises(UnreadableLedgerError) as caught:
        open_ledger(path, clock)
    assert chr(27) not in str(caught.value)


@pytest.fixture
def used(path: Path, clock: ControlledClock) -> Path:
    """A ledger with an open call (4) and a cost (5), closed again."""
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 5)
        writer.other_cost(9, ["2026-11", "2026-12"])
        writer.stop("s")
    return path


@pytest.mark.parametrize(
    ("table", "statement", "message"),
    [
        ("entries", "DELETE FROM entries WHERE id = 4", "missing entries"),
        ("entry_months", "DELETE FROM entry_months", "months do not add up"),
        ("entry_months", "DELETE FROM entry_months WHERE month = '2026-11'", "months do not add"),
        ("entry_months", "INSERT INTO entry_months VALUES (4, '2026-12', 5)", "months do not add"),
        ("entries", "UPDATE entries SET amount_micro_usd = -5 WHERE id = 4", "damaged"),
        ("entries", "UPDATE entries SET kind = 'other' WHERE id = 6", "damaged"),
    ],
)
@pytest.mark.parametrize("read_only", [False, True])
def test_missing_or_impossible_rows_make_the_ledger_unreadable(
    used: Path, clock: ControlledClock, table: str, statement: str, message: str, read_only: bool
) -> None:
    with raw(used) as connection:
        change_protected(connection, table, statement)
    with pytest.raises(UnreadableLedgerError, match=message):
        open_ledger(used, clock, read_only=read_only)


@pytest.mark.parametrize("name", ["entries", "entries_call"])
def test_a_page_that_lost_a_row_makes_the_ledger_unreadable(
    used: Path, clock: ControlledClock, name: str
) -> None:
    with raw(used) as connection:
        [page] = connection.execute(
            "SELECT rootpage FROM sqlite_schema WHERE name = ?", (name,)
        ).fetchone()
        [page_size] = connection.execute("PRAGMA page_size").fetchone()
    content = bytearray(used.read_bytes())
    # Bytes 3 and 4 of a page hold its number of rows.
    count = slice((page - 1) * page_size + 3, (page - 1) * page_size + 5)
    content[count] = (int.from_bytes(content[count]) - 1).to_bytes(2)
    used.write_bytes(content)
    with pytest.raises(UnreadableLedgerError, match="damaged"):
        open_ledger(used, clock)


def test_damaged_text_in_the_schema_makes_the_ledger_unreadable(
    path: Path, clock: ControlledClock
) -> None:
    content = path.read_bytes()
    assert b"entries_no_update" in content
    # Not UTF-8, so sqlite3 cannot even decode SQLite's own error message.
    path.write_bytes(content.replace(b"entries_no_update", b"entries_no\xffupdate", 1))
    with pytest.raises(UnreadableLedgerError, match="damaged"):
        open_ledger(path, clock)


def test_a_ledger_damaged_after_opening_is_reported_as_unreadable(
    path: Path, clock: ControlledClock
) -> None:
    with open_ledger(path, clock) as ledger:
        with raw(path) as connection:
            connection.executescript("DROP TABLE entry_months; DROP TABLE entries")
        with pytest.raises(UnreadableLedgerError, match="no such table"):
            ledger.entries()
        with pytest.raises(UnreadableLedgerError, match="no such table"):
            ledger.months(1)


def test_a_missing_table_makes_the_ledger_unreadable(path: Path, clock: ControlledClock) -> None:
    with raw(path) as connection:
        connection.execute("DROP TABLE metadata")
    with pytest.raises(UnreadableLedgerError, match="no such table"):
        open_ledger(path, clock)


def test_a_missing_first_entry_makes_the_ledger_unreadable(
    path: Path, clock: ControlledClock
) -> None:
    with raw(path) as connection:
        change_protected(connection, "entries", "DELETE FROM entries")
    with pytest.raises(UnreadableLedgerError, match="no create entry"):
        open_ledger(path, clock)


def test_months_without_an_entry_make_the_ledger_unreadable(
    path: Path, clock: ControlledClock
) -> None:
    with raw(path) as connection:
        # Off is SQLite's default, so another program could leave this behind.
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("INSERT INTO entry_months VALUES (4, '2026-12', 1)")
    with pytest.raises(UnreadableLedgerError, match="missing entry"):
        open_ledger(path, clock)


@pytest.mark.parametrize("content", [b"", b"not a database, but longer than a header"])
def test_a_file_that_is_not_a_database_is_unreadable(
    tmp_path: Path, clock: ControlledClock, content: bytes
) -> None:
    path = tmp_path / "other.db"
    path.write_bytes(content)
    with pytest.raises(UnreadableLedgerError):
        open_ledger(path, clock)
    assert path.read_bytes() == content


def test_a_database_without_tables_is_unreadable(tmp_path: Path, clock: ControlledClock) -> None:
    path = tmp_path / "main.db"
    with raw(path) as connection:
        connection.execute("PRAGMA user_version = 1")  # Writes the first page, but no table.
    assert path.stat().st_size > 0
    with pytest.raises(UnreadableLedgerError, match="it is empty"):
        open_ledger(path, clock)


def test_an_empty_file_is_unreadable_and_keeps_the_files_beside_it(
    tmp_path: Path, clock: ControlledClock
) -> None:
    path = tmp_path / "main.db"
    for name in ("main.db", "main.db-journal", "main.db-wal"):
        (tmp_path / name).touch()
    for read_only in (True, False):
        with pytest.raises(UnreadableLedgerError, match="it is empty"):
            open_ledger(path, clock, read_only=read_only)
    assert len(list(tmp_path.iterdir())) == 3


def test_a_damaged_database_is_unreadable(path: Path, clock: ControlledClock) -> None:
    content = path.read_bytes()
    path.write_bytes(content[:100] + b"\xff" * (len(content) - 100))
    with pytest.raises(UnreadableLedgerError):
        open_ledger(path, clock)


@pytest.mark.parametrize("read_only", [False, True])
def test_every_connection_uses_the_rollback_journal_and_extra_sync(
    path: Path, clock: ControlledClock, read_only: bool
) -> None:
    with open_ledger(path, clock, read_only=read_only) as ledger:
        settings = [
            ledger._connection.execute(f"PRAGMA {name}").fetchone()[0]
            for name in ("journal_mode", "synchronous", "foreign_keys")
        ]
    assert settings == ["delete", 3, 1]


@pytest.mark.parametrize("read_only", [False, True])
def test_a_ledger_switched_to_wal_is_unreadable_and_gets_no_new_files(
    path: Path, clock: ControlledClock, read_only: bool
) -> None:
    with raw(path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
    before = sorted(path.parent.iterdir())
    with pytest.raises(UnreadableLedgerError, match="uses WAL"):
        open_ledger(path, clock, read_only=read_only)
    assert sorted(path.parent.iterdir()) == before


def test_a_read_only_ledger_reads_but_writes_nothing_and_leaves_no_new_file(
    path: Path, clock: ControlledClock
) -> None:
    before = path.read_bytes()
    with open_ledger(path, clock, read_only=True) as ledger:
        assert len(ledger.entries()) == 3
        with pytest.raises(LedgerWriteError, match="readonly"), ledger.write() as writer:
            writer.stop("not allowed")
        assert list(path.parent.iterdir()) == [path]
    assert list(path.parent.iterdir()) == [path]
    assert path.read_bytes() == before


def test_a_read_only_ledger_can_be_read_while_another_connection_is_writing(
    path: Path, clock: ControlledClock
) -> None:
    with open_ledger(path, clock) as writing, writing.write() as writer:
        writer.stop("not committed yet")
        with open_ledger(path, clock, read_only=True) as reading:
            assert len(reading.entries()) == 3


def _fail_to_write(path: str, now: str) -> None:
    clock = ControlledClock(now)
    with open_ledger(Path(path), clock, busy_seconds=0.05) as ledger:
        with pytest.raises(LedgerBusyError), ledger.write() as writer:
            writer.stop("two writers at once")


def test_opening_a_ledger_keeps_the_write_lock_this_process_holds(
    path: Path, clock: ControlledClock
) -> None:
    """On Linux, closing any handle to a file drops all of the process's locks on it."""
    with open_ledger(path, clock) as writing, writing.write() as writer:
        writer.stop("not committed yet")
        open_ledger(path, clock, read_only=True).close()
        open_ledger(path, clock).close()
        assert exit_code(start_worker(_fail_to_write, str(path), START)) == 0


def test_a_busy_ledger_is_refused_after_a_bounded_wait(path: Path, clock: ControlledClock) -> None:
    with raw(path) as other, open_ledger(path, clock, busy_seconds=0.05) as ledger:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(LedgerBusyError), ledger.write():
            pytest.fail("the block started without the write lock")
        other.execute("COMMIT")
        assert len(ledger.entries()) == 3
        assert ledger._connection.execute("PRAGMA busy_timeout").fetchone() == (50,)


def test_a_commit_that_stays_busy_keeps_nothing(path: Path, clock: ControlledClock) -> None:
    with raw(path) as reader, open_ledger(path, clock, busy_seconds=0.05) as ledger:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM entries").fetchall()
        with pytest.raises(LedgerBusyError), ledger.write() as writer:
            writer.stop("too late")
        reader.execute("COMMIT")
        assert len(ledger.entries()) == 3
        with ledger.write() as writer:
            writer.stop("in time")
        assert ledger.entries()[-1].reason == "in time"


def test_a_failed_rollback_is_a_write_error(path: Path, clock: ControlledClock) -> None:
    class FailingConnection(sqlite3.Connection):
        def rollback(self) -> None:
            raise sqlite3.OperationalError("disk I/O error")

    with open_ledger(path, clock, connection_type=FailingConnection) as ledger:
        with pytest.raises(LedgerWriteError, match="disk I/O error"), ledger.write():
            raise RuntimeError("the caller failed first")
    with open_ledger(path, clock) as ledger:
        assert len(ledger.entries()) == 3


def test_an_interrupted_write_that_another_program_undoes_first_is_no_error(
    path: Path, clock: ControlledClock
) -> None:
    class OvertakenConnection(sqlite3.Connection):
        def close(self) -> None:
            super().close()
            with raw(path) as other:
                other.execute("BEGIN IMMEDIATE")

    before = path.read_bytes()
    assert exit_code(start_worker(crash_during_a_write, str(path), START)) == CRASH
    with open_ledger(path, clock, connection_type=OvertakenConnection) as ledger:
        assert len(ledger.entries()) == 3
    assert path.read_bytes() == before


def test_an_interrupted_write_that_cannot_be_checked_on_a_copy_is_a_write_error(
    path: Path, clock: ControlledClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    assert exit_code(start_worker(crash_during_a_write, str(path), START)) == CRASH
    before = path.read_bytes()
    monkeypatch.setattr("freelunch.ledger.store.shutil.copyfile", full)
    with pytest.raises(LedgerWriteError, match=r"on a copy: No space left on device$"):
        open_ledger(path, clock)
    assert path.read_bytes() == before
    assert path.with_name("main.db-journal").exists()
    assert not temporary_files(path)


def test_the_clock_is_read_only_with_the_write_lock(path: Path) -> None:
    checks = []

    class LockCheckingClock(ControlledClock):
        def now(self) -> datetime:
            with raw(path) as other:
                other.execute("PRAGMA busy_timeout = 0")
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    other.execute("BEGIN IMMEDIATE")
            checks.append("locked")
            return super().now()

    with open_ledger(path, LockCheckingClock()) as ledger, ledger.write() as writer:
        writer.stop("s")
    assert checks == ["locked"]


def test_a_ledger_locked_by_a_commit_is_busy_and_not_unreadable(
    path: Path, clock: ControlledClock
) -> None:
    with raw(path) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(LedgerBusyError):
            open_ledger(path, clock, busy_seconds=0.05)


def test_a_model_waits_only_as_long_as_it_is_told(path: Path, clock: ControlledClock) -> None:
    with open_ledger_for_model(path, clock, real_provider=False, busy_seconds=0.05) as ledger:
        assert ledger._connection.execute("PRAGMA busy_timeout").fetchone() == (50,)


def test_an_interrupted_write_is_unreadable_until_a_writer_rolls_it_back(
    path: Path, clock: ControlledClock
) -> None:
    before = path.read_bytes()
    assert exit_code(start_worker(crash_during_a_write, str(path), START)) == CRASH
    journal = path.with_name("main.db-journal")
    assert journal.exists()
    assert path.read_bytes() != before
    with pytest.raises(UnreadableLedgerError, match="any command that writes rolls it back"):
        open_ledger(path, clock, read_only=True)
    assert journal.exists()

    with open_ledger(path, clock) as ledger:
        assert len(ledger.entries()) == 3
    assert not journal.exists()
    with open_ledger(path, clock, read_only=True) as ledger:
        assert len(ledger.entries()) == 3
