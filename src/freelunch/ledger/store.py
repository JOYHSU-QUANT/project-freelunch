"""Creating, opening, reading, and appending to a ledger file."""

import contextlib
import dataclasses
import functools
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any, Concatenate, Literal, Self

from freelunch.clock import UtcClock
from freelunch.ledger.errors import (
    ClockBehindError,
    InterruptedWriteError,
    InvalidLedgerNameError,
    LedgerBusyError,
    LedgerError,
    LedgerExistsError,
    LedgerWriteError,
    MarkMismatchError,
    MissingLedgerError,
    RejectedEntryError,
    UnreadableLedgerError,
)
from freelunch.ledger.files import flush, holds_a_write
from freelunch.ledger.money import check_micro_usd, split, split_evenly
from freelunch.ledger.paths import (
    TEMPORARY,
    check_file_name,
    check_new_file_name,
    companion_paths,
    is_copy_name,
    journals_of,
)
from freelunch.ledger.schema import (
    COUNTED_KINDS,
    CURRENT_VERSION,
    TABLES,
    TRIGGERS,
    Kind,
    Mark,
    expected_schema,
    schema_entries,
)

BUSY_SECONDS = 5.0
NEW_LEDGER = "new ledger"  # The reason of the stop and block every ledger starts with.
OVERRUN = "the call cost more than its reservation"  # The reason of an automatic block.
_DAMAGE_CHECKS = (  # Queries that return a row only for a damaged ledger.
    ("PRAGMA foreign_key_check", "it has rows that refer to a missing entry"),
    ("SELECT 1 WHERE (SELECT count(*) <> max(id) FROM entries)", "it has missing entries"),
    (
        "SELECT 1 FROM entries LEFT JOIN"
        " (SELECT entry_id, sum(amount_micro_usd) AS total FROM entry_months GROUP BY entry_id)"
        " ON entry_id = id WHERE total IS NOT"
        f" CASE WHEN kind IN ({COUNTED_KINDS}) THEN amount_micro_usd END",
        "it has an entry whose months do not add up to its amount",
    ),
)
_CORRECTED = "settlement.amount_micro_usd + coalesce(corrected.difference, 0)"


def _spending_query(settled_cost: str) -> str:
    """Opening spend, open reservations, and `settled_cost` for each settled call."""
    return f"""
WITH costs (day, month_micro_usd, day_micro_usd) AS (
    SELECT substr(written_at, 1, 10), amount_micro_usd, daily_micro_usd
    FROM entries WHERE kind = 'opening_spend'
    UNION ALL
    SELECT day, cost, cost FROM (
        SELECT substr(reservation.written_at, 1, 10) AS day,
            coalesce({settled_cost}, reservation.amount_micro_usd) AS cost
        FROM entries AS reservation LEFT JOIN entries AS settlement
            ON settlement.kind = 'settlement' AND settlement.call_id = reservation.call_id
        LEFT JOIN (
            SELECT original_id, sum(amount_micro_usd) AS difference
            FROM entries WHERE kind = 'correction' GROUP BY original_id
        ) AS corrected ON corrected.original_id = settlement.id
        WHERE reservation.kind = 'reservation'
            AND reservation.written_at >= substr(:today, 1, 7)  -- Skips the lookups for old calls.
    )
)
SELECT
    coalesce(sum(month_micro_usd) FILTER (WHERE substr(day, 1, 7) = substr(:today, 1, 7)), 0),
    coalesce(sum(day_micro_usd) FILTER (WHERE day = :today), 0)
FROM costs"""


_COUNTED_FOR_OPENING_SPEND = _spending_query(_CORRECTED)
_COUNTED_FOR_LIMITS = _spending_query(f"max(settlement.amount_micro_usd, {_CORRECTED})")


@dataclass(frozen=True)
class Entry:
    """One row of the entries table. The field order is the column order."""

    id: int
    kind: Kind
    written_at: str
    call_id: str | None = None
    amount_micro_usd: int | None = None
    daily_micro_usd: int | None = None
    reserved_micro_usd: int | None = None
    original_id: int | None = None
    reason: str | None = None
    conversion: str | None = None
    line_file: str | None = None
    line_number: int | None = None
    line_sha256: str | None = None


_COLUMNS = [field.name for field in dataclasses.fields(Entry)]
_INSERT = f"INSERT INTO entries ({', '.join(_COLUMNS)}) VALUES (:{', :'.join(_COLUMNS)})"
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM entries"


@dataclass(frozen=True)
class Spending:
    """Spending in one UTC month and in one of its days."""

    month_micro_usd: int
    day_micro_usd: int


@dataclass(frozen=True)
class OpenCall:
    """A reserved call without a settlement, which counts as its reservation until it has one."""

    call_id: str
    reserved_micro_usd: int
    reserved_at: str


@dataclass(frozen=True)
class LedgerCopy:
    """The whole content of a readable ledger as of one moment, and what identifies it."""

    content: bytes = field(repr=False)
    mark: Mark
    created_at: str
    latest_at: str
    entry_count: int


@dataclass(frozen=True)
class UnrecordedLine:
    """The line of an unrecorded-cost file that a settlement or correction handles."""

    file: str
    number: int
    sha256: str


def utc_text(now: datetime) -> str:
    """The one text format for times, which sorts in time order."""
    if now.utcoffset() != timedelta(0):
        raise ValueError("the clock must give timezone-aware UTC times")
    return now.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def utc_day(now: datetime) -> str:
    """The UTC day limits and opening spend count in, as `YYYY-MM-DD`."""
    return utc_text(now)[:10]


def check_cost_months(months: list[str], now: str) -> None:
    """Refuse a cost of only one month (`YYYY-MM`) after the one of `now`, a UTC day or time."""
    if len(months) == 1 and months[0] > now[:7]:
        raise RejectedEntryError(
            f"a cost cannot have been paid in {months[0]} yet; only a cost of several months can"
            " count in later ones"
        )


def check_received_month(month: str, now: str) -> None:
    """Refuse income from a month (`YYYY-MM`) after the one of `now`, a UTC day or time."""
    if month > now[:7]:
        raise RejectedEntryError(f"income cannot have been received in {month} yet")


def _entry(row: tuple[Any, ...]) -> Entry:
    [entry_id, kind, *rest] = row
    return Entry(entry_id, Kind(kind), *rest)


@contextmanager
def _errors_as(otherwise: type[LedgerError]) -> Iterator[None]:
    """Turn SQLite errors into ledger errors: a busy file, a broken rule, or `otherwise`."""
    try:
        yield
    except sqlite3.ProgrammingError:
        raise  # A mistake in the calling code, such as using a closed ledger.
    except sqlite3.Error as error:
        code = getattr(error, "sqlite_errorcode", 0)
        # Extended codes keep the primary code in the low byte.
        if code & 0xFF == sqlite3.SQLITE_BUSY:
            raise LedgerBusyError("another connection is using the ledger") from error
        if isinstance(error, sqlite3.IntegrityError):
            raise RejectedEntryError(str(error)) from error
        if code == sqlite3.SQLITE_READONLY_ROLLBACK:  # Only a read-only open can meet it.
            raise InterruptedWriteError(
                "a write was interrupted; any command that writes rolls it back, if that makes the"
                " ledger readable"
            ) from error
        raise otherwise(str(error)) from error
    except UnicodeDecodeError as error:
        # What sqlite3 raises when an error message quotes damaged text from the file.
        raise otherwise(f"it is damaged: {error}") from error


class Ledger:
    """An open ledger. `open_ledger` and `open_copy` make one. Close it or use it in a `with`."""

    def __init__(self, connection: sqlite3.Connection, clock: UtcClock, mark: Mark) -> None:
        self._connection = connection
        self._clock = clock
        self._mark = mark

    @property
    def mark(self) -> Mark:
        return self._mark

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def copy(self) -> LedgerCopy:
        """All of this ledger, even while another connection is writing. Not inside `write`."""
        with _errors_as(UnreadableLedgerError):
            return _checked_copy(self._connection)

    def entries(self) -> list[Entry]:
        """Every entry, oldest first."""
        with _errors_as(UnreadableLedgerError):
            rows = self._connection.execute(f"{_SELECT} ORDER BY id").fetchall()
        return [_entry(row) for row in rows]

    def open_calls(self) -> list[OpenCall]:
        """Every call without a settlement, oldest first."""
        with _errors_as(UnreadableLedgerError):
            rows = self._connection.execute(
                "SELECT call_id, amount_micro_usd, written_at FROM entries AS reservation"
                " WHERE kind = 'reservation' AND NOT EXISTS ("
                "SELECT 1 FROM entries"
                " WHERE kind = 'settlement' AND call_id = reservation.call_id"
                ") ORDER BY id"
            ).fetchall()
        return [OpenCall(*row) for row in rows]

    def active(self, control: Literal[Kind.STOP, Kind.BLOCK]) -> list[Entry]:
        """Every stop since the last resume, or every block since the last lift, oldest first.

        The control is in effect unless the list is empty.
        """
        end = {Kind.STOP: Kind.RESUME, Kind.BLOCK: Kind.LIFT}[control]
        query = f"{_SELECT} WHERE kind IN (?, ?) ORDER BY id"
        with _errors_as(UnreadableLedgerError):
            rows = self._connection.execute(query, (control, end)).fetchall()
        if not rows:  # Every ledger starts stopped and blocked, so never read this as cleared.
            raise UnreadableLedgerError(f"it has no {control} entry")
        active: list[Entry] = []
        for entry in map(_entry, rows):
            active = [*active, entry] if entry.kind is control else []
        return active

    def months(self, entry_id: int) -> dict[str, int]:
        """The micro-USD an entry stores for each month, earliest first."""
        with _errors_as(UnreadableLedgerError):
            return dict(
                self._connection.execute(
                    "SELECT month, amount_micro_usd FROM entry_months"
                    " WHERE entry_id = ? ORDER BY month",
                    (entry_id,),
                )
            )

    def counted_months(self, entry_id: int) -> dict[str, int]:
        """What an entry counts for in each of its months with its corrections, earliest first."""
        with _errors_as(UnreadableLedgerError):
            return _counted_months(self._connection, entry_id)

    def refund_months(
        self, original_id: int, micro_usd: int, months: Iterable[str] | None = None
    ) -> dict[str, int]:
        """What `Writer.refund` would store for each month."""
        with _errors_as(UnreadableLedgerError):
            return _refund_months(self._connection, original_id, micro_usd, months)

    def correction_months(self, original_id: int, correct_micro_usd: int) -> dict[str, int]:
        """The signed differences `Writer.correct` would store for each month."""
        with _errors_as(UnreadableLedgerError):
            return _correction_months(self._connection, original_id, correct_micro_usd)

    def overrun_reservation(self, call_id: str | None, cost_micro_usd: int) -> int | None:
        """The reservation of a call if this cost is above it, which also adds a block."""
        with _errors_as(UnreadableLedgerError):
            return _overrun_reservation(self._connection, call_id, cost_micro_usd)

    def counted_for_opening_spend(self, today: str) -> Spending:
        """What new opening spend must leave out, for the UTC day `today` and its month.

        It holds earlier opening spend, open reservations, and what settled calls cost after
        correction. Check limits with `counted_for_limits`, which never goes below a settlement.
        """
        return self._spending(_COUNTED_FOR_OPENING_SPEND, today)

    def counted_for_limits(self, today: str) -> Spending:
        """What has used up the limits of the UTC day `today` and its month.

        It holds opening spend, open reservations, and what settled calls cost after correction,
        but never less than their settlements.
        """
        return self._spending(_COUNTED_FOR_LIMITS, today)

    def _spending(self, query: str, today: str) -> Spending:
        with _errors_as(UnreadableLedgerError):
            return Spending(*self._connection.execute(query, {"today": today}).fetchone())

    @contextmanager
    def write(self) -> Iterator["Writer"]:
        """One transaction: every entry appended in the `with` block is kept, or none is.

        Anything read from this ledger inside the block sees those entries and stays true until
        the block ends, so check a condition and append what depends on it in the same block.
        """
        with _errors_as(LedgerWriteError):
            self._connection.execute("BEGIN IMMEDIATE")
        try:
            # Read after the lock, so a writer that waited cannot use an outdated time.
            writer = Writer(self._connection, utc_text(self._clock.now()))
            try:
                yield writer
            finally:
                writer._ended = True
            if writer._failure is not None:  # The caller caught it.
                raise writer._failure
            with _errors_as(LedgerWriteError):
                self._connection.execute("COMMIT")
        except BaseException:
            with _errors_as(LedgerWriteError):
                self._connection.rollback()
            raise


def _counted_months(connection: sqlite3.Connection, entry_id: int) -> dict[str, int]:
    return dict(
        connection.execute(
            "SELECT month, sum(entry_months.amount_micro_usd)"
            " FROM entry_months JOIN entries ON entries.id = entry_id"
            " WHERE entry_id = :id OR (kind = 'correction' AND original_id = :id)"
            " GROUP BY month ORDER BY month",
            {"id": entry_id},
        )
    )


def _refund_months(
    connection: sqlite3.Connection,
    original_id: int,
    micro_usd: int,
    months: Iterable[str] | None,
) -> dict[str, int]:
    """Split a refund in the proportions the original counts for, or over only `months`."""
    counted = _counted_months(connection, original_id)
    # The database rejects a month the original does not cover, even with no weight here.
    weights = {month: counted.get(month, 0) for month in (counted if months is None else months)}
    return split(micro_usd, weights)


def _correction_months(
    connection: sqlite3.Connection, original_id: int, correct_micro_usd: int
) -> dict[str, int]:
    """What each month lacks to hold what it would, had the correct amount been entered first."""
    counted = _counted_months(connection, original_id)
    refunded = connection.execute(
        "SELECT original_id FROM entries WHERE id = ? AND kind = 'refund'", (original_id,)
    ).fetchone()
    target = (
        _refund_months(connection, refunded[0], correct_micro_usd, counted)
        if refunded
        else split_evenly(correct_micro_usd, counted)
    )
    return {month: target[month] - counted[month] for month in counted}


def _reservation(connection: sqlite3.Connection, call_id: str | None) -> tuple[str, int] | None:
    """The UTC month and amount of a call's reservation."""
    row: tuple[str, int] | None = connection.execute(
        "SELECT substr(written_at, 1, 7), amount_micro_usd FROM entries"
        " WHERE kind = 'reservation' AND call_id = ?",
        (call_id,),
    ).fetchone()
    return row


def _overrun_reservation(
    connection: sqlite3.Connection, call_id: str | None, cost_micro_usd: int
) -> int | None:
    reservation = _reservation(connection, call_id)
    return reservation[1] if reservation and cost_micro_usd > reservation[1] else None


def _whole_entry[**P](
    method: Callable[Concatenate["Writer", P], int],
) -> Callable[Concatenate["Writer", P], int]:
    """Remember a failure in any part of adding an entry, so the transaction cannot commit."""

    @functools.wraps(method)
    def add(self: "Writer", /, *args: P.args, **kwargs: P.kwargs) -> int:
        if self._ended or self._failure is not None:
            raise LedgerWriteError(
                "this transaction has ended or had an entry rejected"
            ) from self._failure
        try:
            with _errors_as(LedgerWriteError):
                return method(self, *args, **kwargs)
        except BaseException as error:
            self._failure = error
            raise

    return add


class Writer:
    """Appends entries within one transaction. Every method that adds an entry returns its ID.

    Only `Ledger.write` makes one. The database rejects an entry that breaks a rule. That undoes
    the whole transaction, and `write` raises the error again if the caller caught it.
    """

    def __init__(self, connection: sqlite3.Connection, now: str) -> None:
        self._connection = connection
        self._now = now
        self._ended = False
        self._failure: BaseException | None = None

    @property
    def now(self) -> str:
        """The time every entry of this transaction gets."""
        return self._now

    def check_ready(self) -> None:
        """Refuse a clock behind the latest entry, or a read-only file, before any entry is added.

        Adding an entry fails for both as well, but only after the caller has read the totals.
        """
        with _errors_as(LedgerWriteError):
            self._latest_id()
            # Changes nothing, but SQLite refuses it on a file that `BEGIN IMMEDIATE` accepts.
            self._connection.execute("DELETE FROM entries WHERE 0")

    @_whole_entry
    def opening_spend(self, month_micro_usd: int, day_micro_usd: int) -> int:
        """Spending outside this ledger, in the current UTC month and the part of it today."""
        return self._append(
            Kind.OPENING_SPEND, amount_micro_usd=month_micro_usd, daily_micro_usd=day_micro_usd
        )

    @_whole_entry
    def reserve(self, call_id: str, micro_usd: int) -> int:
        return self._append(Kind.RESERVATION, call_id=call_id, amount_micro_usd=micro_usd)

    @_whole_entry
    def settle(
        self,
        call_id: str,
        micro_usd: int,
        *,
        line: UnrecordedLine | None = None,
        reason: str | None = None,
    ) -> int:
        """What a call cost, in the UTC month of its reservation.

        A cost above the reservation also appends a block.
        """
        reservation = _reservation(self._connection, call_id)
        entry_id = self._append(
            Kind.SETTLEMENT,
            {reservation[0]: micro_usd} if reservation else {},
            line=line,
            call_id=call_id,
            amount_micro_usd=micro_usd,
            reason=reason,
        )
        self._block_overrun(call_id, micro_usd)
        return entry_id

    @_whole_entry
    def other_cost(
        self,
        micro_usd: int,
        months: Iterable[str],
        *,
        reason: str | None = None,
        conversion: str | None = None,
    ) -> int:
        """A cost in the month (`YYYY-MM`) it was paid, or spread evenly over all it covers."""
        months = list(dict.fromkeys(months))
        check_cost_months(months, self._now)
        return self._append(
            Kind.OTHER_COST,
            split_evenly(micro_usd, months),
            amount_micro_usd=micro_usd,
            reason=reason,
            conversion=conversion,
        )

    @_whole_entry
    def income(
        self,
        micro_usd: int,
        month: str,
        *,
        reason: str | None = None,
        conversion: str | None = None,
    ) -> int:
        """Money received, before fees, in the UTC month (`YYYY-MM`) it was received."""
        check_received_month(month, self._now)
        return self._append(
            Kind.INCOME,
            {month: micro_usd},
            amount_micro_usd=micro_usd,
            reason=reason,
            conversion=conversion,
        )

    @_whole_entry
    def refund(
        self,
        original_id: int,
        micro_usd: int,
        *,
        months: Iterable[str] | None = None,
        reason: str | None = None,
        conversion: str | None = None,
    ) -> int:
        """Money returned for an entry, split over its months in their current proportions.

        `months` limits it to the affected months when it is for part of the period.
        """
        return self._append(
            Kind.REFUND,
            _refund_months(self._connection, original_id, micro_usd, months),
            original_id=original_id,
            amount_micro_usd=micro_usd,
            reason=reason,
            conversion=conversion,
        )

    @_whole_entry
    def credit_purchase(
        self, micro_usd: int, *, reason: str | None = None, conversion: str | None = None
    ) -> int:
        """Buying provider credit, which is not a cost. Record its fee with `other_cost`."""
        return self._append(
            Kind.CREDIT_PURCHASE, amount_micro_usd=micro_usd, reason=reason, conversion=conversion
        )

    @_whole_entry
    def correct(
        self,
        original_id: int,
        correct_micro_usd: int,
        *,
        line: UnrecordedLine | None = None,
        reason: str | None = None,
        conversion: str | None = None,
    ) -> int:
        """Append the difference that makes an entry count as `correct_micro_usd`.

        Each month ends with what it would hold had the correct amount been entered first. A
        corrected settlement above its reservation also appends a block.
        """
        check_micro_usd(correct_micro_usd)
        months = _correction_months(self._connection, original_id, correct_micro_usd)
        entry_id = self._append(
            Kind.CORRECTION,
            months,
            line=line,
            original_id=original_id,
            amount_micro_usd=sum(months.values()),
            reason=reason,
            conversion=conversion,
        )
        [call_id] = self._connection.execute(
            "SELECT call_id FROM entries WHERE id = ?", (original_id,)
        ).fetchone()
        self._block_overrun(call_id, correct_micro_usd)
        return entry_id

    @_whole_entry
    def stop(self, reason: str) -> int:
        return self._append(Kind.STOP, reason=reason)

    @_whole_entry
    def resume(self, reason: str) -> int:
        return self._append(Kind.RESUME, reason=reason)

    @_whole_entry
    def block(self, reason: str) -> int:
        return self._append(Kind.BLOCK, reason=reason)

    @_whole_entry
    def lift(self, reason: str) -> int:
        return self._append(Kind.LIFT, reason=reason)

    def _append(
        self,
        kind: Kind,
        months: dict[str, int] | None = None,
        *,
        line: UnrecordedLine | None = None,
        **fields: Any,
    ) -> int:
        if line is not None:
            fields |= {
                "line_file": line.file,
                "line_number": line.number,
                "line_sha256": line.sha256,
            }
        for name, value in fields.items():
            if name.endswith("_micro_usd"):
                check_micro_usd(value)
        entry_id = self._latest_id() + 1
        self._connection.executemany(
            "INSERT INTO entry_months VALUES (?, ?, ?)",
            [(entry_id, month, amount) for month, amount in (months or {}).items()],
        )
        entry = Entry(entry_id, kind, self._now, **fields)
        self._connection.execute(_INSERT, dataclasses.asdict(entry))
        return entry.id

    def _latest_id(self) -> int:
        """The latest entry's ID, once this transaction's time is known not to be earlier."""
        latest: tuple[int, str] | None = self._connection.execute(
            "SELECT id, written_at FROM entries ORDER BY id DESC LIMIT 1"
        ).fetchone()
        [latest_id, latest_time] = latest or (0, "")
        if self._now < latest_time:
            raise ClockBehindError(
                f"the time {self._now} is earlier than the latest entry's, {latest_time}"
            )
        return latest_id

    def _block_overrun(self, call_id: str | None, cost_micro_usd: int) -> None:
        reserved = _overrun_reservation(self._connection, call_id, cost_micro_usd)
        if reserved is not None:
            self._append(
                Kind.BLOCK,
                reason=OVERRUN,
                call_id=call_id,
                reserved_micro_usd=reserved,
                amount_micro_usd=cost_micro_usd,
            )


def _connect(
    path: Path,
    mode: Literal["ro", "rw"],
    busy_seconds: float,
    connection_type: type[sqlite3.Connection] = sqlite3.Connection,
) -> sqlite3.Connection:
    """Connect to an existing file. Neither mode creates one."""
    connection = sqlite3.connect(
        f"{path.absolute().as_uri()}?mode={mode}",
        uri=True,
        timeout=busy_seconds,
        factory=connection_type,
        isolation_level=None,  # `Ledger.write` controls the transactions.
    )
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        # FULL could lose the latest commit if the power fails right after it.
        connection.execute("PRAGMA synchronous = EXTRA")
        connection.execute("PRAGMA journal_mode = DELETE").fetchone()
    except BaseException:
        connection.close()
        raise
    return connection


def _uses_wal(path: Path) -> bool:
    """Whether the file's header asks for WAL, read without creating a file or taking a lock.

    SQLite must read it: on Linux and macOS, opening and closing the file ourselves would
    release the locks that this process's other connections hold on it.
    """
    # A commit by another connection can make this unlocked read fail. The checks that follow
    # do take a lock, so they decide whether the file is readable.
    with contextlib.suppress(sqlite3.Error):
        with contextlib.closing(
            sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
        ) as connection:
            return connection.serialize()[18:20] == b"\x02\x02"
    return False


def _create_file(path: Path, content: bytes) -> None:
    """Write a file that must not exist yet, for SQLite to open next."""
    try:
        for companion in companion_paths(path):
            # SQLite would delete a journal it finds beside an empty file.
            if companion.exists():
                raise LedgerExistsError(f"{companion.resolve()} is left from another ledger")
        with path.open("xb") as file:
            file.write(content)
    except FileExistsError:
        raise LedgerExistsError(f"{path.resolve()} already exists") from None
    except OSError as error:
        raise LedgerWriteError(f"cannot create {path.resolve()}: {error.strerror}") from error


def create_ledger(path: Path, clock: UtcClock, mark: Mark, *, reason: str | None = None) -> str:
    """Create a stopped and blocked ledger at a path that must not exist yet.

    Returns the time of its first entries. `reason` says why it takes the place of another one.
    Only `admin` and tests call this. After a failure the file stays and is unreadable.
    """
    check_new_file_name(path)
    _create_file(path, b"")
    with _errors_as(LedgerWriteError):
        connection = _connect(path, "rw", BUSY_SECONDS)
        with Ledger(connection, clock, mark) as ledger, ledger.write() as writer:
            for table in TABLES:
                connection.execute(table)
            connection.execute("INSERT INTO metadata VALUES (?, ?)", (mark, CURRENT_VERSION))
            for trigger in TRIGGERS:
                connection.execute(trigger)
            writer._append(Kind.CREATE, reason=reason)
            writer.stop(NEW_LEDGER)
            writer.block(NEW_LEDGER)
    return writer.now


def restore_ledger(
    path: Path, clock: UtcClock, copy: LedgerCopy, *, source: str, reason: str
) -> str:
    """Make a stopped and blocked ledger from a copy, at a temporary path that must not exist.

    Returns the time of the entries it adds, which name the file `source` it came from.
    Only `admin` and tests call this. After a failure the file stays, and may lack those entries,
    so it must never get the ledger's final name.
    """
    check_new_file_name(path)
    if TEMPORARY not in path.name:
        raise InvalidLedgerNameError(f"{path.name!r} is not a temporary name")
    _create_file(path, copy.content)
    with _errors_as(LedgerWriteError):
        connection = _connect(path, "rw", BUSY_SECONDS)
        with Ledger(connection, clock, copy.mark) as ledger, ledger.write() as writer:
            writer._append(Kind.RESTORE, reason=reason)
            writer.stop(f"restored from {source}")
            writer.block(f"restored from {source}")
    return writer.now


def save_copy(path: Path, copy: LedgerCopy, *, sync: Callable[[int], None] = os.fsync) -> None:
    """Save a copy under a new backup name, and return only once it is on disk and readable."""
    _check_copy_name(path)
    _create_file(path, copy.content)
    try:
        flush(path, sync)
    except OSError as error:
        raise LedgerWriteError(f"cannot save {path.resolve()}: {error.strerror}") from error
    if read_copy(path) != copy:
        raise LedgerWriteError(f"{path.resolve()} differs from what was written to it")


def read_copy(path: Path) -> LedgerCopy:
    """Read a backup or an archived ledger, without changing it or creating a file."""
    _check_copy_name(path)
    _require_file(path)
    for journal in journals_of(path):
        if holds_a_write(journal):
            raise UnreadableLedgerError(f"{path} may be incomplete without {journal.name}")
    [connection, copy] = _open(path, "ro", BUSY_SECONDS, sqlite3.Connection)
    connection.close()
    return copy


def open_copy(copy: LedgerCopy, clock: UtcClock) -> Ledger:
    """Open a copy in memory, where nothing can be written."""
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.deserialize(copy.content)
    connection.execute("PRAGMA query_only = ON")
    return Ledger(connection, clock, copy.mark)


def _check_copy_name(path: Path) -> None:
    if not is_copy_name(path):
        raise InvalidLedgerNameError(f"{path.name!r} is not a backup or an archived ledger")


def _snapshot(connection: sqlite3.Connection) -> bytes:
    """The whole file as of one moment, while other connections may be committing."""
    connection.execute("BEGIN")
    try:
        # Reading takes the lock that keeps commits out. An empty file must stop here, because
        # `serialize` would write to it.
        if not connection.execute("SELECT 1 FROM sqlite_schema").fetchone():
            raise UnreadableLedgerError("it is empty")
        content = connection.serialize()
        connection.execute("COMMIT")
        return content
    except BaseException:
        connection.rollback()  # Does nothing if SQLite already ended the transaction.
        raise


def _verified_mark(connection: sqlite3.Connection) -> Mark:
    """The ledger's mark, once everything that makes a ledger unreadable is ruled out."""
    rows = connection.execute("SELECT mark, schema_version FROM metadata").fetchall()
    if len(rows) != 1:
        raise UnreadableLedgerError(f"it has {len(rows)} metadata rows instead of 1")
    [(mark, version)] = rows
    if version != CURRENT_VERSION:
        raise UnreadableLedgerError(f"its schema version is {version!r}, not {CURRENT_VERSION}")
    if tuple(schema_entries(connection)) != expected_schema():
        raise UnreadableLedgerError("its schema differs from the expected one")
    if mark not in Mark:
        raise UnreadableLedgerError(f"its mark is {mark!r}")
    if connection.execute("SELECT kind FROM entries WHERE id = 1").fetchone() != (Kind.CREATE,):
        raise UnreadableLedgerError("it has no create entry")
    [damage] = connection.execute("PRAGMA integrity_check(1)").fetchone()
    if damage != "ok":
        raise UnreadableLedgerError(f"it is damaged: {damage!r}")
    connection.execute(_SELECT).fetchall()  # Fails on text that is not valid UTF-8.
    for query, problem in _DAMAGE_CHECKS:
        if connection.execute(query).fetchone():
            raise UnreadableLedgerError(problem)
    return Mark(mark)


def _checked_copy(connection: sqlite3.Connection) -> LedgerCopy:
    content = _snapshot(connection)
    # On a read-only connection, SQLite's integrity check skips the CHECK constraints.
    with contextlib.closing(sqlite3.connect(":memory:")) as copy:
        copy.deserialize(content)
        mark = _verified_mark(copy)
        [created_at] = copy.execute("SELECT written_at FROM entries WHERE id = 1").fetchone()
        [latest_at, count] = copy.execute(
            "SELECT written_at, id FROM entries ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return LedgerCopy(content, mark, created_at, latest_at, count)


def require_ledger(path: Path) -> None:
    """Refuse a path without a ledger, before anything is created beside it."""
    check_file_name(path)
    _require_file(path)


def _require_file(path: Path) -> None:
    try:
        found = path.is_file()
    except OSError as error:  # Not being allowed to look does not make the ledger missing.
        raise UnreadableLedgerError(f"cannot read {path.resolve()}: {error.strerror}") from error
    if not found:
        raise MissingLedgerError(f"there is no ledger at {path.resolve()}")


def open_ledger(
    path: Path,
    clock: UtcClock,
    *,
    read_only: bool = False,
    busy_seconds: float = BUSY_SECONDS,
    connection_type: type[sqlite3.Connection] = sqlite3.Connection,
) -> Ledger:
    """Open an existing ledger of either mark. A run uses `open_ledger_for_model` instead."""
    require_ledger(path)
    if not read_only and os.path.lexists(companion_paths(path)[0]):
        try:
            _open(path, "ro", busy_seconds, connection_type)[0].close()
        except InterruptedWriteError:
            _check_rollback(path)
    [connection, copy] = _open(path, "ro" if read_only else "rw", busy_seconds, connection_type)
    return Ledger(connection, clock, copy.mark)


def _check_rollback(path: Path) -> None:
    """Refuse a ledger that stays unreadable once its interrupted write is undone.

    This undoes it only in a copy, because SQLite deletes the journal of a damaged ledger too.
    """
    prefix = f"{path.name}{TEMPORARY}"  # So one that a crash leaves is listed as a leftover.
    try:
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=prefix) as folder:
            copy = Path(folder) / path.name
            shutil.copyfile(path, copy)
            with contextlib.suppress(FileNotFoundError):  # Another command just undid the write.
                shutil.copyfile(companion_paths(path)[0], companion_paths(copy)[0])
            [connection, _] = _open(copy, "rw", BUSY_SECONDS, sqlite3.Connection)
            connection.close()
    except OSError as error:
        raise LedgerWriteError(
            f"cannot check the interrupted write on a copy: {error.strerror}"
        ) from error


def _open(
    path: Path,
    mode: Literal["ro", "rw"],
    busy_seconds: float,
    connection_type: type[sqlite3.Connection],
) -> tuple[sqlite3.Connection, LedgerCopy]:
    """Connect to a ledger file once it is known to be readable."""
    if path.stat().st_size == 0:  # SQLite would delete the files beside it, even read-only.
        raise UnreadableLedgerError("it is empty")
    # Checked before the real connection, which could create files beside a WAL file.
    if _uses_wal(path):
        raise UnreadableLedgerError(f"{path.resolve()} uses WAL instead of a rollback journal")
    with _errors_as(UnreadableLedgerError):
        connection = _connect(path, mode, busy_seconds, connection_type)
        try:
            return connection, _checked_copy(connection)
        except BaseException:
            connection.close()
            raise


def open_ledger_for_model(
    path: Path,
    clock: UtcClock,
    *,
    real_provider: bool,
    busy_seconds: float = BUSY_SECONDS,
    connection_type: type[sqlite3.Connection] = sqlite3.Connection,
) -> Ledger:
    """Open the ledger for a run, which must have the mark its model needs."""
    ledger = open_ledger(path, clock, busy_seconds=busy_seconds, connection_type=connection_type)
    needed = Mark.LIVE if real_provider else Mark.TEST
    if ledger.mark is not needed:
        ledger.close()
        raise MarkMismatchError(f"this model needs a {needed} ledger, not a {ledger.mark} one")
    return ledger
