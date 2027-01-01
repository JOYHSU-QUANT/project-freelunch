"""The progress and run log of one ledger's runs, in one append-only table beside the ledger.

Every record holds the progress after it, so both are saved together or not at all.
"""

import contextlib
import dataclasses
import shutil
import sqlite3
import tempfile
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


@contextmanager
def if_unsaved(*lost: str) -> Iterator[None]:
    """Add to the error what the run log now lacks, so that a human still sees it."""
    try:
        yield
    except StateError as error:
        raise StateError("; ".join([str(error), *lost])) from error


class _RefusedError(Exception):
    """A reason of our own to refuse a file or value. `_errors` adds what it concerns."""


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
    CONSTRAINT "a run begins with its start record" CHECK ((run = id) = (event = 'start')),
    CONSTRAINT "a request and its outcome have a step"
        CHECK (step IS NOT NULL OR event IN ('start', 'unknown', 'end')),
    CONSTRAINT "a call that was made has an ID, a cost, and an answer or error"
        CHECK (call_id IS NOT NULL AND cost_micro_usd IS NOT NULL AND detail IS NOT NULL
            OR event NOT IN ('answered', 'failed', 'settlement_failed')),
    CONSTRAINT "a rejection and an end have a reason"
        CHECK (reason IS NOT NULL OR event NOT IN ('rejected', 'end'))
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

    def __init__(self, connection: sqlite3.Connection, clock: UtcClock, path: Path) -> None:
        self._connection = connection
        self._clock = clock
        self._path = path
        records = self.records()
        self._last = records[-1] if records else None
        self._run: int | None = None

    @property
    def next_item(self) -> int:
        """The recorded progress, across all runs."""
        return self._last.next_item if self._last else 0

    def records(self) -> list[Record]:
        """Every record of every run, oldest first."""
        with _errors(f"cannot read {self._path}"):
            rows = self._connection.execute(_SELECT).fetchall()
        return [Record(id_, run, Event(event), *rest) for id_, run, event, *rest in rows]

    def start(self, recovered: Iterable[tuple[str, int]]) -> None:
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
        with self._writing(Event.START):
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
        with self._writing(event):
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
                    models=_kept_models(models),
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

    def _writing(self, event: Event) -> contextlib.AbstractContextManager[None]:
        return _errors(f"cannot write the {event} record to {self._path}")

    def _append(self, *records: Record) -> None:
        with _transaction(self._connection):
            self._connection.executemany(_INSERT, map(dataclasses.asdict, records))
        self._last = records[-1]


def _kept(text: str | None) -> str | None:
    return None if text is None else kept_text(_checked(text))


def _kept_models(models: tuple[str, ...] | None) -> str | None:
    if models is None:
        return None
    if not isinstance(models, tuple):  # A text would be split into its letters.
        raise _RefusedError(f"a record cannot hold {type(models).__name__} as a tuple of models")
    return kept_text(", ".join(map(_checked, models)))


def _checked(text: str) -> str:
    if not isinstance(text, str):  # Such as the model name of an odd reply.
        raise _RefusedError(f"a record cannot hold {type(text).__name__} as text")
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
    path = state_path(ledger).resolve()
    with _errors(f"cannot use {path}"):
        _check_interrupted_write(path)
        connection = sqlite3.connect(
            path, timeout=busy_seconds, isolation_level=None, factory=connection_type
        )
    with contextlib.closing(connection):
        with _errors(f"cannot use {path}"):
            _prepare(connection)
        yield RunLog(connection, clock, path)


def _check_interrupted_write(path: Path) -> None:
    """Refuse a file that is unusable once SQLite finishes or undoes an interrupted write.

    This tries it only on a copy, because SQLite then deletes the journal, even of a damaged file.
    """
    journal, wal = (path.with_name(f"{path.name}{end}") for end in ("-journal", "-wal"))
    beside = [file for file in (journal, wal) if file.exists()]
    if not beside:
        return
    if not path.exists() or path.stat().st_size == 0:
        # A crash while the file was created leaves an empty one, and a journal that says so.
        if path.exists() and beside == [journal] and _is_of_a_new_file(journal):
            return
        raise _RefusedError(f"{beside[0].name} is left without its data; move it away")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f"{path.name}-") as folder:
        for file in (path, *beside):
            shutil.copyfile(file, Path(folder) / file.name)
        copy = sqlite3.connect(Path(folder) / path.name, isolation_level=None)
        with contextlib.closing(copy):
            _prepare(copy)
            copy.execute(_SELECT).fetchall()  # Text can be damaged where the check does not look.


def _is_of_a_new_file(journal: Path) -> bool:
    """Whether the journal is empty, or its header says that the file had no pages before."""
    with journal.open("rb") as file:
        header = file.read(20)
    return not header or header[16:] == bytes(4)


def _prepare(connection: sqlite3.Connection) -> None:
    # FULL could lose the latest commit if the power fails right after it.
    connection.execute("PRAGMA synchronous = EXTRA")
    # Before the transaction, which gives even an empty file a page. It undoes a cut-off write.
    [pages] = connection.execute("PRAGMA page_count").fetchone()
    with _transaction(connection):
        found = connection.execute("SELECT sql FROM sqlite_schema ORDER BY rowid").fetchall()
        if pages == 0:
            for statement in SCHEMA:
                connection.execute(statement)
        elif found != [(statement,) for statement in SCHEMA]:
            raise _RefusedError("its schema differs from the expected one")
        [damage] = connection.execute("PRAGMA integrity_check(1)").fetchone()
        if damage != "ok":
            raise _RefusedError(f"it is damaged: {damage!r}")
    # Only now, because it can change the file.
    connection.execute("PRAGMA journal_mode = DELETE").fetchone()


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        connection.rollback()
        raise


@contextmanager
def _errors(problem: str) -> Iterator[None]:
    """Turn every way a file or value can fail into one error that says what it concerns."""
    try:
        yield
    except (_RefusedError, sqlite3.Error, OSError, OverflowError, UnicodeError) as error:
        raise StateError(f"{problem}: {error}") from error
