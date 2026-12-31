"""The progress and run log of one ledger's runs, in one append-only table beside the ledger.

Every record holds the progress after it, so both are saved together or not at all.
"""

import contextlib
import dataclasses
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from freelunch.clock import UtcClock, utc_text
from freelunch.state.text import KEPT_CHARACTERS, kept_text

BUSY_SECONDS = 5.0


class StateError(Exception):
    """The file cannot be read or written, so the run must make no further model calls."""


class Event(StrEnum):
    START = "start"
    UNKNOWN = "unknown"
    REQUEST = "request"
    ANSWERED = "answered"
    FAILED = "failed"
    REJECTED = "rejected"
    SETTLEMENT_FAILED = "settlement_failed"
    END = "end"


# Changing any statement makes files of the earlier version unreadable.
SCHEMA = (
    f"""CREATE TABLE records (
    id INTEGER PRIMARY KEY,
    run INTEGER NOT NULL,
    event TEXT NOT NULL CHECK (event IN ({", ".join(f"'{event}'" for event in Event)})),
    written_at TEXT NOT NULL,
    next_item INTEGER NOT NULL CHECK (next_item >= 0),
    step INTEGER CHECK (step > 0),
    reason TEXT CHECK (length(reason) <= {KEPT_CHARACTERS}),
    detail TEXT CHECK (length(detail) <= {KEPT_CHARACTERS}),
    models TEXT CHECK (length(models) <= {KEPT_CHARACTERS}),
    prompt_length INTEGER CHECK (prompt_length >= 0),
    max_output_tokens INTEGER,
    call_id TEXT,
    cost_micro_usd INTEGER CHECK (cost_micro_usd >= 0),
    note TEXT CHECK (length(note) <= {KEPT_CHARACTERS}),
    input_tokens INTEGER,
    output_tokens INTEGER,
    CONSTRAINT "a run begins with its start record" CHECK ((run = id) = (event = 'start'))
) STRICT""",
    """CREATE TRIGGER records_no_update BEFORE UPDATE ON records BEGIN
    SELECT RAISE(ABORT, 'records cannot change');
END""",
    """CREATE TRIGGER records_no_delete BEFORE DELETE ON records BEGIN
    SELECT RAISE(ABORT, 'records cannot be deleted');
END""",
    # This also stops INSERT OR REPLACE, which would delete the old row unseen.
    """CREATE TRIGGER records_insert BEFORE INSERT ON records BEGIN
    SELECT RAISE(ABORT, 'records are numbered in order and never replaced')
    WHERE NEW.id IS NOT (SELECT coalesce(max(id), 0) + 1 FROM records);
END""",
)


@dataclass(frozen=True)
class Record:
    """One row. The field order is the column order."""

    id: int
    run: int  # The ID of the run's start record.
    event: Event
    written_at: str
    next_item: int  # The progress after this record: the work item the agent does next.
    step: int | None = None
    reason: str | None = None  # The typed reason of a rejection, or why a run ended.
    detail: str | None = None  # The decision behind a request, an answer, or an error.
    models: str | None = None  # Those that may answer a request, or the one that did.
    prompt_length: int | None = None  # In characters. The prompt itself is never kept.
    max_output_tokens: int | None = None
    call_id: str | None = None  # As in the ledger.
    cost_micro_usd: int | None = None
    note: str | None = None  # Why the cost is not the reported one.
    input_tokens: int | None = None
    output_tokens: int | None = None


_COLUMNS = [field.name for field in dataclasses.fields(Record)]
_INSERT = f"INSERT INTO records ({', '.join(_COLUMNS)}) VALUES (:{', :'.join(_COLUMNS)})"
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM records ORDER BY id"


def state_path(ledger: Path) -> Path:
    """No ledger name can hold a dot, so this is never the name of another ledger or its files."""
    return ledger.with_name(f"{ledger.stem}.state{ledger.suffix}")


class RunLog:
    """Reads the earlier runs and appends the records of one new run. `open_run_log` makes one."""

    def __init__(self, connection: sqlite3.Connection, clock: UtcClock) -> None:
        self._connection = connection
        self._clock = clock
        records = self.records()
        self._last = records[-1] if records else None
        self._run: int | None = None

    @property
    def next_item(self) -> int:
        """The recorded progress, across all runs."""
        return self._last.next_item if self._last else 0

    def records(self) -> list[Record]:
        """Every record of every run, oldest first."""
        with _errors():
            rows = self._connection.execute(_SELECT).fetchall()
        return [Record(id_, run, Event(event), *rest) for id_, run, event, *rest in rows]

    def start(self, recovered: Iterable[tuple[str, int]] = ()) -> None:
        """Begin the run, and record each earlier call whose outcome is unknown.

        `recovered` holds the ID and settled cost of each call that the ledger still had open. A
        request without an outcome is unknown too, even if its call was settled or never made.
        """
        calls: list[tuple[str | None, int | None]] = list(recovered)
        events = [
            record.event
            for record in self.records()
            if record.event not in (Event.START, Event.END)
        ]
        if not calls and events[-1:] == [Event.REQUEST]:
            calls = [(None, None)]
        run = self._next_id
        start = Record(run, run, Event.START, utc_text(self._clock.now()), self.next_item)
        self._append(
            start,
            *(
                dataclasses.replace(
                    start, id=id_, event=Event.UNKNOWN, call_id=call_id, cost_micro_usd=cost
                )
                for id_, (call_id, cost) in enumerate(calls, run + 1)
            ),
        )
        self._run = run

    def add(
        self,
        event: Event,
        *,
        next_item: int | None = None,
        step: int | None = None,
        reason: str | None = None,
        detail: str | None = None,
        models: tuple[str, ...] | None = None,
        prompt_length: int | None = None,
        max_output_tokens: int | None = None,
        call_id: str | None = None,
        cost_micro_usd: int | None = None,
        note: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        """Append one record, and the progress if `next_item` is given.

        It returns only once the record is on disk. It cuts and masks every free text.
        """
        if self._run is None:
            raise StateError("the run has no start record yet")
        self._append(
            Record(
                self._next_id,
                self._run,
                event,
                utc_text(self._clock.now()),
                self.next_item if next_item is None else next_item,
                step=step,
                reason=_kept(reason),
                detail=_kept(detail),
                models=None if models is None else kept_text(", ".join(map(_checked, models))),
                prompt_length=prompt_length,
                max_output_tokens=max_output_tokens,
                call_id=call_id,
                cost_micro_usd=cost_micro_usd,
                note=_kept(note),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        )

    @property
    def _next_id(self) -> int:
        return self._last.id + 1 if self._last else 1

    def _append(self, *records: Record) -> None:
        with _transaction(self._connection):
            self._connection.executemany(_INSERT, map(dataclasses.asdict, records))
        self._last = records[-1]


def _kept(text: str | None) -> str | None:
    return None if text is None else kept_text(_checked(text))


def _checked(text: str) -> str:
    if not isinstance(text, str):  # Such as the model name of an odd reply.
        raise StateError(f"a record cannot hold {type(text).__name__} as text")
    return text


@contextmanager
def open_run_log(
    ledger: Path,
    clock: UtcClock,
    *,
    busy_seconds: float = BUSY_SECONDS,
    connection_type: type[sqlite3.Connection] = sqlite3.Connection,
) -> Iterator[RunLog]:
    """Open the run log beside a ledger, or create it, while the caller holds the run lock.

    It refuses a file that is damaged or has another schema.
    """
    path = state_path(ledger)
    journal = path.with_name(f"{path.name}-journal")
    if not os.path.lexists(path) and os.path.lexists(journal):
        # SQLite would delete it, though the file it belongs to may still need it.
        raise StateError(f"{journal.resolve()} is left without its file; move it to that file")
    try:
        with _errors():
            connection = sqlite3.connect(
                path, timeout=busy_seconds, isolation_level=None, factory=connection_type
            )
    except StateError as error:
        raise StateError(f"cannot open {path.resolve()}: {error}") from error
    with contextlib.closing(connection):
        try:
            _prepare(connection)
            log = RunLog(connection, clock)
        except StateError as error:
            raise StateError(f"cannot use {path.resolve()}: {error}") from error
        yield log


def _prepare(connection: sqlite3.Connection) -> None:
    with _errors():
        # FULL could lose the latest commit if the power fails right after it.
        connection.execute("PRAGMA synchronous = EXTRA")
    with _transaction(connection):
        found = connection.execute("SELECT sql FROM sqlite_schema ORDER BY rowid").fetchall()
        if not found:
            for statement in SCHEMA:
                connection.execute(statement)
        elif found != [(statement,) for statement in SCHEMA]:
            raise StateError("its schema differs from the expected one")
        [damage] = connection.execute("PRAGMA integrity_check(1)").fetchone()
        if damage != "ok":
            raise StateError(f"it is damaged: {damage!r}")
    with _errors():  # Only now, because it can change the file.
        connection.execute("PRAGMA journal_mode = DELETE").fetchone()


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[None]:
    with _errors():
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            connection.execute("COMMIT")
        except BaseException:
            connection.rollback()
            raise


@contextmanager
def _errors() -> Iterator[None]:
    """Turn every way SQLite can fail into one error, also for a value it cannot store."""
    try:
        yield
    except (sqlite3.Error, OverflowError, UnicodeError) as error:
        raise StateError(str(error)) from error
