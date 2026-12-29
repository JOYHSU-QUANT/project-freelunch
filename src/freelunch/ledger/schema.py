"""The ledger's tables and the triggers that keep it append-only.

The database enforces the entry rules SQLite can express, so those hold for every writer. `store`
splits amounts over months and adds overrun blocks. Changing any statement here changes the
schema, which needs a new `CURRENT_VERSION`.
"""

import functools
import sqlite3
from enum import StrEnum

CURRENT_VERSION = 1


class Mark(StrEnum):
    TEST = "test"
    LIVE = "live"


class Kind(StrEnum):
    CREATE = "create"
    RESTORE = "restore"
    OPENING_SPEND = "opening_spend"
    RESERVATION = "reservation"
    SETTLEMENT = "settlement"
    CORRECTION = "correction"
    OTHER_COST = "other_cost"
    INCOME = "income"
    REFUND = "refund"
    CREDIT_PURCHASE = "credit_purchase"
    STOP = "stop"
    RESUME = "resume"
    BLOCK = "block"
    LIFT = "lift"


_D = "[0-9]"
_MONTH = f"{_D * 4}-{_D * 2}"
_TIME = f"{_MONTH}-{_D * 2}T{_D * 2}:{_D * 2}:{_D * 2}.{_D * 6}Z"
_BLANKS = "' ' || char(9, 10, 13)"

# The kinds that store the months they count in. Opening spend also counts toward success, in
# the UTC month it was written.
COUNTED_KINDS = "'settlement', 'correction', 'other_cost', 'income', 'refund'"

TABLES = (
    """
CREATE TABLE metadata (
    mark TEXT NOT NULL CHECK (mark IN ('test', 'live')),
    schema_version INTEGER NOT NULL
) STRICT""",
    # A block for an overrun stores the call's actual cost in amount_micro_usd. A correction
    # stores a signed difference. The line_ columns name a line of an unrecorded-cost file.
    f"""
CREATE TABLE entries (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN (
        'create', 'restore', 'opening_spend', 'reservation', 'settlement', 'correction',
        'other_cost', 'income', 'refund', 'credit_purchase', 'stop', 'resume', 'block', 'lift'
    )),
    written_at TEXT NOT NULL CHECK (
        written_at GLOB '{_TIME}'
        AND substr(written_at, 12, 2) < '24'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(written_at, 1, 19)) IS substr(written_at, 1, 19)
    ),
    call_id TEXT CHECK (trim(call_id, {_BLANKS}) <> ''),
    amount_micro_usd INTEGER,
    daily_micro_usd INTEGER,
    reserved_micro_usd INTEGER,
    original_id INTEGER REFERENCES entries (id),
    reason TEXT CHECK (trim(reason, {_BLANKS}) <> ''),
    conversion TEXT CHECK (trim(conversion, {_BLANKS}) <> ''),
    line_file TEXT CHECK (trim(line_file, {_BLANKS}) <> ''),
    line_number INTEGER CHECK (line_number > 0),
    line_sha256 TEXT CHECK (length(line_sha256) = 64 AND line_sha256 NOT GLOB '*[^0-9a-f]*'),
    CONSTRAINT "the first entry, and only the first, is a create entry"
        CHECK ((id = 1) = (kind = 'create')),
    CONSTRAINT "a reservation or settlement needs a call ID, and only a block may also have one"
        CHECK (kind = 'block' OR (call_id IS NOT NULL) = (kind IN ('reservation', 'settlement'))),
    CONSTRAINT "this kind of entry must have an amount, or must not have one"
        CHECK ((amount_micro_usd IS NOT NULL) = (
            kind IN (
                'opening_spend', 'reservation', 'settlement', 'correction',
                'other_cost', 'income', 'refund', 'credit_purchase'
            )
            OR (kind = 'block' AND call_id IS NOT NULL)
        )),
    CONSTRAINT "only a correction can be negative"
        CHECK (kind = 'correction' OR amount_micro_usd >= 0),
    CONSTRAINT "this kind of entry must be above zero"
        CHECK (
            kind NOT IN ('other_cost', 'income', 'refund', 'credit_purchase')
            OR amount_micro_usd > 0
        ),
    CONSTRAINT "a zero correction must name an unrecorded-cost line"
        CHECK (kind <> 'correction' OR amount_micro_usd <> 0 OR line_file IS NOT NULL),
    CONSTRAINT "opening spend needs a daily portion within its monthly amount"
        CHECK (
            (daily_micro_usd IS NOT NULL) = (kind = 'opening_spend')
            AND coalesce(daily_micro_usd BETWEEN 0 AND amount_micro_usd, 1)
        ),
    CONSTRAINT "an overrun block needs a cost above its reservation"
        CHECK (
            (reserved_micro_usd IS NOT NULL) = (kind = 'block' AND call_id IS NOT NULL)
            AND coalesce(amount_micro_usd > reserved_micro_usd, 1)
        ),
    CONSTRAINT "a correction or refund, and nothing else, names its original entry"
        CHECK ((original_id IS NOT NULL) = (kind IN ('correction', 'refund'))),
    CONSTRAINT "a stop, resume, block, or lift needs a reason"
        CHECK (reason IS NOT NULL OR kind NOT IN ('stop', 'resume', 'block', 'lift')),
    CONSTRAINT "only money entered by a human can have a currency conversion"
        CHECK (
            conversion IS NULL
            OR kind IN ('correction', 'other_cost', 'income', 'refund', 'credit_purchase')
        ),
    CONSTRAINT "an unrecorded-cost line needs its file, number, and hash"
        CHECK (
            (line_file IS NULL) = (line_number IS NULL)
            AND (line_file IS NULL) = (line_sha256 IS NULL)
        ),
    CONSTRAINT "only a settlement or correction can name an unrecorded-cost line"
        CHECK (line_file IS NULL OR kind IN ('settlement', 'correction'))
) STRICT""",
    # Written before the entry they belong to, so the entry's trigger can check them and
    # nothing can be added afterward.
    f"""
CREATE TABLE entry_months (
    entry_id INTEGER NOT NULL REFERENCES entries (id) DEFERRABLE INITIALLY DEFERRED,
    month TEXT NOT NULL CHECK (
        month GLOB '{_MONTH}' AND substr(month, 6) BETWEEN '01' AND '12'
    ),
    amount_micro_usd INTEGER NOT NULL,
    PRIMARY KEY (entry_id, month)
) STRICT, WITHOUT ROWID""",
    # Every reservation and settlement looks up its call.
    "CREATE INDEX entries_call ON entries (call_id, kind) WHERE call_id IS NOT NULL",
)

# Created after the metadata row, which they would reject.
TRIGGERS = (
    """
CREATE TRIGGER metadata_no_insert BEFORE INSERT ON metadata BEGIN
    SELECT RAISE(ABORT, 'metadata cannot change');
END""",
    """
CREATE TRIGGER metadata_no_update BEFORE UPDATE ON metadata BEGIN
    SELECT RAISE(ABORT, 'metadata cannot change');
END""",
    """
CREATE TRIGGER metadata_no_delete BEFORE DELETE ON metadata BEGIN
    SELECT RAISE(ABORT, 'metadata cannot change');
END""",
    """
CREATE TRIGGER entries_no_update BEFORE UPDATE ON entries BEGIN
    SELECT RAISE(ABORT, 'entries cannot change');
END""",
    """
CREATE TRIGGER entries_no_delete BEFORE DELETE ON entries BEGIN
    SELECT RAISE(ABORT, 'entries cannot be deleted');
END""",
    """
CREATE TRIGGER entry_months_no_update BEFORE UPDATE ON entry_months BEGIN
    SELECT RAISE(ABORT, 'entries cannot change');
END""",
    """
CREATE TRIGGER entry_months_no_delete BEFORE DELETE ON entry_months BEGIN
    SELECT RAISE(ABORT, 'entries cannot be deleted');
END""",
    """
CREATE TRIGGER entry_months_insert BEFORE INSERT ON entry_months BEGIN
    SELECT RAISE(ABORT, 'stored months cannot change, and new ones need the next entry ID')
    WHERE NEW.entry_id IS NOT (SELECT coalesce(max(id), 0) + 1 FROM entries)
        OR EXISTS (SELECT 1 FROM entry_months WHERE entry_id = NEW.entry_id AND month = NEW.month);
END""",
    # The numbering rule also stops INSERT OR REPLACE, which would delete the old row unseen.
    f"""
CREATE TRIGGER entries_insert BEFORE INSERT ON entries BEGIN
    SELECT RAISE(ABORT, 'entries are numbered in order and never replaced')
    WHERE NEW.id IS NOT (SELECT coalesce(max(id), 0) + 1 FROM entries);

    SELECT RAISE(ABORT, 'the time is earlier than the latest entry')
    WHERE NEW.written_at < (SELECT written_at FROM entries WHERE id = NEW.id - 1);

    SELECT RAISE(ABORT, 'opening spend needs an active stop')
    WHERE NEW.kind = 'opening_spend' AND (
        SELECT kind FROM entries WHERE kind IN ('stop', 'resume') ORDER BY id DESC LIMIT 1
    ) IS NOT 'stop';

    SELECT RAISE(ABORT, 'resume and lift need opening spend after the latest create or restore')
    WHERE NEW.kind IN ('resume', 'lift') AND (
        SELECT kind FROM entries
        WHERE kind IN ('create', 'restore', 'opening_spend') ORDER BY id DESC LIMIT 1
    ) IS NOT 'opening_spend';

    SELECT RAISE(ABORT, 'the call already has a reservation')
    WHERE NEW.kind = 'reservation' AND EXISTS (
        SELECT 1 FROM entries WHERE kind = 'reservation' AND call_id = NEW.call_id
    );

    SELECT RAISE(ABORT, 'the call has no reservation')
    WHERE NEW.kind = 'settlement' AND NOT EXISTS (
        SELECT 1 FROM entries WHERE kind = 'reservation' AND call_id = NEW.call_id
    );

    SELECT RAISE(ABORT, 'the call is already settled')
    WHERE NEW.kind = 'settlement' AND EXISTS (
        SELECT 1 FROM entries WHERE kind = 'settlement' AND call_id = NEW.call_id
    );

    SELECT RAISE(ABORT, 'an overrun block must match the reservation of its call')
    WHERE NEW.kind = 'block' AND NEW.call_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM entries
        WHERE kind = 'reservation' AND call_id = NEW.call_id
            AND amount_micro_usd = NEW.reserved_micro_usd
    );

    SELECT RAISE(ABORT, 'only a settlement, other cost, income, or refund can be corrected')
    WHERE NEW.kind = 'correction' AND NOT EXISTS (
        SELECT 1 FROM entries
        WHERE id = NEW.original_id AND kind IN ('settlement', 'other_cost', 'income', 'refund')
    );

    SELECT RAISE(ABORT, 'only the correction of a settlement can name an unrecorded-cost line')
    WHERE NEW.kind = 'correction' AND NEW.line_file IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM entries WHERE id = NEW.original_id AND kind = 'settlement'
    );

    SELECT RAISE(ABORT, 'only a settlement, other cost, or income can be refunded')
    WHERE NEW.kind = 'refund' AND NOT EXISTS (
        SELECT 1 FROM entries
        WHERE id = NEW.original_id AND kind IN ('settlement', 'other_cost', 'income')
    );

    SELECT RAISE(ABORT, 'the months must add up to the amount, for entries that store months')
    WHERE (SELECT sum(amount_micro_usd) FROM entry_months WHERE entry_id = NEW.id) IS NOT CASE
        WHEN NEW.kind IN ({COUNTED_KINDS}) THEN NEW.amount_micro_usd
    END;

    SELECT RAISE(ABORT, 'a settlement counts only in the month of its reservation')
    WHERE NEW.kind = 'settlement' AND EXISTS (
        SELECT 1 FROM entry_months
        WHERE entry_id = NEW.id AND month <> (
            SELECT substr(written_at, 1, 7) FROM entries
            WHERE kind = 'reservation' AND call_id = NEW.call_id
        )
    );

    SELECT RAISE(ABORT, 'a correction or refund counts only in the months of its original')
    WHERE NEW.original_id IS NOT NULL AND EXISTS (
        SELECT month FROM entry_months WHERE entry_id = NEW.id
        EXCEPT
        SELECT month FROM entry_months WHERE entry_id = NEW.original_id
    );

    SELECT RAISE(ABORT, 'no month can count below zero')
    WHERE EXISTS (
        SELECT 1 FROM entry_months
        WHERE entry_id = NEW.id OR (
            NEW.kind = 'correction' AND entry_id IN (
                SELECT id FROM entries
                WHERE id = NEW.original_id
                    OR (kind = 'correction' AND original_id = NEW.original_id)
            )
        )
        GROUP BY month HAVING sum(amount_micro_usd) < 0
    );
END""",
)

SchemaEntry = tuple[str, str, str, str | None]


def schema_entries(connection: sqlite3.Connection) -> list[SchemaEntry]:
    """Every table, index, trigger, and view in the file, with the SQL that made it."""
    return connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
    ).fetchall()


@functools.cache
def expected_schema() -> tuple[SchemaEntry, ...]:
    """What `schema_entries` must return for a ledger of the current version."""
    connection = sqlite3.connect(":memory:")
    try:
        for statement in TABLES + TRIGGERS:
            connection.execute(statement)
        return tuple(schema_entries(connection))
    finally:
        connection.close()
