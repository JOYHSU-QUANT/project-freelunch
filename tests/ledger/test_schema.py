"""The database itself enforces the rules, proved with plain SQL that skips the ledger module."""

import contextlib
import hashlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from freelunch.ledger import Kind
from freelunch.ledger.schema import CURRENT_VERSION, TABLES, TRIGGERS, expected_schema
from tests.ledger.conftest import insert_entry, raw

# The SHA-256 of each version's schema. A changed schema needs a new CURRENT_VERSION and a new
# line here. Never edit the line of a version that is already merged.
SCHEMAS = {1: "71c8d83af082ab63c0aab2530430557296988dce36fecd3a07882dda1fd2b735"}

SHA = "a" * 64
LINE = {"line_file": "main.db.unrecorded", "line_number": 1, "line_sha256": SHA}


def test_a_changed_schema_needs_a_new_version() -> None:
    digest = hashlib.sha256(repr(expected_schema()).encode()).hexdigest()
    assert SCHEMAS[CURRENT_VERSION] == digest


@pytest.fixture
def db(path: Path) -> Any:
    """A settled call (4, 5), a cost (6), open call (7), and opening spend (8)."""
    with raw(path) as connection:
        insert_entry(connection, kind="reservation", call_id="a", amount_micro_usd=10)
        connection.execute("BEGIN")
        connection.execute("INSERT INTO entry_months VALUES (5, '2026-12', 8)")
        insert_entry(connection, kind="settlement", call_id="a", amount_micro_usd=8)
        connection.execute("INSERT INTO entry_months VALUES (6, '2026-12', 5)")
        insert_entry(connection, kind="other_cost", amount_micro_usd=5)
        connection.execute("COMMIT")
        insert_entry(connection, kind="reservation", call_id="open", amount_micro_usd=10)
        insert_entry(connection, kind="opening_spend", amount_micro_usd=5, daily_micro_usd=5)
        yield connection


# One valid entry of each kind, as fields and the amount it stores for 2026-12.
VALID: dict[str, tuple[dict[str, Any], int | None]] = {
    "restore": ({}, None),
    "opening_spend": ({"amount_micro_usd": 5, "daily_micro_usd": 5}, None),
    "reservation": ({"call_id": "b", "amount_micro_usd": 0}, None),
    "settlement": ({"call_id": "open", "amount_micro_usd": 0} | LINE, 0),
    "correction": ({"original_id": 5, "amount_micro_usd": -8}, -8),
    "other_cost": ({"amount_micro_usd": 1}, 1),
    "income": ({"amount_micro_usd": 1, "conversion": "EUR 1 at 1.1, ECB"}, 1),
    "refund": ({"original_id": 5, "amount_micro_usd": 1}, 1),
    "credit_purchase": ({"amount_micro_usd": 1}, None),
    "stop": ({"reason": "r"}, None),
    "resume": ({"reason": "r"}, None),
    "block": (
        {"reason": "r", "call_id": "a", "reserved_micro_usd": 10, "amount_micro_usd": 11},
        None,
    ),
    "lift": ({"reason": "r"}, None),
}


def _insert(db: sqlite3.Connection, kind: str, fields: dict[str, Any], month: int | None) -> None:
    db.execute("BEGIN")
    if month is not None:
        db.execute("INSERT INTO entry_months VALUES (9, '2026-12', ?)", (month,))
    insert_entry(db, kind=kind, **fields)
    db.execute("COMMIT")


@pytest.mark.parametrize("kind", VALID)
def test_a_valid_entry_of_each_kind_is_accepted(db: sqlite3.Connection, kind: str) -> None:
    _insert(db, kind, *VALID[kind])
    assert db.execute("SELECT kind FROM entries WHERE id = 9").fetchone() == (kind,)


def test_every_kind_has_a_valid_example() -> None:
    assert {*VALID, "create"} == set(Kind)


@pytest.mark.parametrize(
    ("kind", "change", "message"),
    [
        ("gift", {}, "CHECK"),
        ("create", {}, "only the first"),
        ("stop", {"id": 3}, "numbered in order"),
        ("stop", {"id": 10}, "numbered in order"),
        ("stop", {"id": None}, "numbered in order"),
        ("stop", {"written_at": "2026-12-24T03:15:00.123455Z"}, "earlier than the latest"),
        ("stop", {"written_at": "2026-12-25 03:15:00"}, "CHECK"),
        ("stop", {"written_at": "2026-12-25T03:15:00.123456+00:00"}, "CHECK"),
        ("stop", {"written_at": "9999-99-99T99:99:99.999999Z"}, "CHECK"),
        ("stop", {"written_at": "2027-02-29T00:00:00.000000Z"}, "CHECK"),
        ("stop", {"written_at": "2026-12-24T24:00:00.000000Z"}, "CHECK"),
        ("stop", {"reserved_micro_usd": 1}, "above its reservation"),
        ("stop", {"reason": None}, "needs a reason"),
        ("resume", {"reason": None}, "needs a reason"),
        ("block", {"reason": None}, "needs a reason"),
        ("lift", {"reason": None}, "needs a reason"),
        ("stop", {"reason": " \t\r\n"}, "CHECK"),
        ("stop", {"call_id": "a"}, "call ID"),
        ("stop", {"amount_micro_usd": 1}, "amount"),
        ("reservation", {"call_id": None}, "call ID"),
        ("reservation", {"call_id": " "}, "CHECK"),
        ("reservation", {"call_id": "a"}, "already has a reservation"),
        ("reservation", {"amount_micro_usd": None}, "amount"),
        ("reservation", {"amount_micro_usd": -1}, "negative"),
        ("reservation", {"amount_micro_usd": 1.5}, "REAL"),
        ("settlement", {"call_id": None}, "no reservation"),
        ("settlement", {"call_id": "a"}, "already settled"),
        ("settlement", {"call_id": "unknown"}, "no reservation"),
        ("settlement", {"amount_micro_usd": -1}, "months must add up"),
        ("settlement", {"line_file": None}, "file, number, and hash"),
        ("settlement", {"line_number": None}, "file, number, and hash"),
        ("settlement", {"line_sha256": None}, "file, number, and hash"),
        ("settlement", {"line_number": 0}, "CHECK"),
        ("settlement", {"line_file": " "}, "CHECK"),
        ("settlement", {"line_sha256": "A" * 64}, "CHECK"),
        ("settlement", {"line_sha256": "a" * 63}, "CHECK"),
        ("settlement", {"conversion": "x"}, "conversion"),
        ("other_cost", LINE, "unrecorded-cost line"),
        ("other_cost", {"amount_micro_usd": 2}, "months must add up"),
        ("other_cost", {"original_id": 6}, "months of its original|names its original"),
        ("opening_spend", {"daily_micro_usd": None}, "daily portion"),
        ("opening_spend", {"daily_micro_usd": 6}, "daily portion"),
        ("opening_spend", {"daily_micro_usd": -1}, "daily portion"),
        ("credit_purchase", {"daily_micro_usd": 1}, "daily portion"),
        ("credit_purchase", {"conversion": " "}, "CHECK"),
        ("block", {"amount_micro_usd": 10}, "above its reservation"),
        ("block", {"reserved_micro_usd": 9}, "match the reservation"),
        ("block", {"reserved_micro_usd": None}, "match the reservation"),
        ("block", {"call_id": None}, "amount"),
        ("block", {"call_id": "unknown"}, "match the reservation"),
        ("correction", {"original_id": None}, "can be corrected"),
        ("correction", {"original_id": 4}, "can be corrected"),
        ("correction", {"original_id": 99}, "can be corrected"),
        ("correction", {"amount_micro_usd": -7}, "months must add up"),
        ("refund", {"original_id": None}, "can be refunded"),
        ("refund", {"original_id": 4}, "can be refunded"),
    ],
)
def test_an_entry_that_breaks_a_rule_is_rejected(
    db: sqlite3.Connection, kind: str, change: dict[str, Any], message: str
) -> None:
    fields, month = VALID.get(kind, ({}, None))
    before = db.execute("SELECT * FROM entries").fetchall()
    with pytest.raises(sqlite3.IntegrityError, match=message):
        _insert(db, kind, fields | change, month)
    db.rollback()
    assert db.execute("SELECT * FROM entries").fetchall() == before


@pytest.mark.parametrize("kind", ["settlement", "correction", "other_cost", "income", "refund"])
def test_an_entry_that_covers_months_cannot_leave_them_out(
    db: sqlite3.Connection, kind: str
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="months must add up"):
        _insert(db, kind, VALID[kind][0], None)


@pytest.mark.parametrize("kind", ["stop", "reservation", "credit_purchase"])
def test_an_entry_that_stores_no_months_cannot_have_any(db: sqlite3.Connection, kind: str) -> None:
    fields = VALID[kind][0]
    with pytest.raises(sqlite3.IntegrityError, match="months must add up"):
        _insert(db, kind, fields, fields.get("amount_micro_usd", 0))


@pytest.mark.parametrize(("kind", "original_id"), [("correction", 6), ("refund", 6), ("refund", 5)])
def test_a_correction_or_refund_cannot_use_a_month_its_original_does_not_cover(
    db: sqlite3.Connection, kind: str, original_id: int
) -> None:
    db.execute("BEGIN")
    db.execute("INSERT INTO entry_months VALUES (9, '2026-11', 1)")
    with pytest.raises(sqlite3.IntegrityError, match="months of its original"):
        insert_entry(db, kind=kind, original_id=original_id, amount_micro_usd=1)


@pytest.mark.parametrize("kind", ["other_cost", "income", "refund", "correction"])
def test_no_entry_can_make_a_month_count_below_zero(db: sqlite3.Connection, kind: str) -> None:
    db.execute("BEGIN")
    db.execute("INSERT INTO entry_months VALUES (9, '2026-11', 6), (9, '2026-12', 4)")
    insert_entry(db, kind="other_cost", amount_micro_usd=10)
    db.execute("INSERT INTO entry_months VALUES (10, '2026-11', 8), (10, '2026-12', -5)")
    original = {"original_id": 9} if kind in ("refund", "correction") else {}
    with pytest.raises(sqlite3.IntegrityError, match="below zero"):
        insert_entry(db, kind=kind, amount_micro_usd=3, **original)


@pytest.mark.parametrize("kind", ["other_cost", "income", "refund", "credit_purchase"])
def test_money_entered_by_a_human_must_be_above_zero(db: sqlite3.Connection, kind: str) -> None:
    fields, month = VALID[kind]
    with pytest.raises(sqlite3.IntegrityError, match="must be above zero"):
        _insert(db, kind, fields | {"amount_micro_usd": 0}, None if month is None else 0)


def test_only_the_correction_of_a_settlement_can_name_an_unrecorded_cost_line(
    db: sqlite3.Connection,
) -> None:
    fields = {"original_id": 6, "amount_micro_usd": 1} | LINE
    with pytest.raises(sqlite3.IntegrityError, match="only the correction of a settlement"):
        _insert(db, "correction", fields, 1)
    db.rollback()
    _insert(db, "correction", fields | {"original_id": 5}, 1)


def test_months_and_metadata_store_only_integers(db: sqlite3.Connection) -> None:
    db.execute("BEGIN")
    with pytest.raises(sqlite3.IntegrityError, match="REAL"):
        db.execute("INSERT INTO entry_months VALUES (9, '2026-12', 0.5)")
    with contextlib.closing(sqlite3.connect(":memory:")) as empty:
        empty.execute(TABLES[0])
        with pytest.raises(sqlite3.IntegrityError, match="REAL"):
            empty.execute("INSERT INTO metadata VALUES ('test', 1.5)")


def test_the_first_entry_must_be_a_create_entry() -> None:
    with contextlib.closing(sqlite3.connect(":memory:")) as empty:
        for statement in TABLES + TRIGGERS:
            empty.execute(statement)
        with pytest.raises(sqlite3.IntegrityError, match="the first entry"):
            empty.execute(
                "INSERT INTO entries (id, kind, written_at, reason)"
                " VALUES (1, 'stop', '2026-12-24T03:15:00.123456Z', 'r')"
            )


def test_a_settlement_cannot_count_in_another_month_than_its_reservation(
    db: sqlite3.Connection,
) -> None:
    db.execute("BEGIN")
    db.execute("INSERT INTO entry_months VALUES (9, '2026-11', 3)")
    with pytest.raises(sqlite3.IntegrityError, match="month of its reservation"):
        insert_entry(db, kind="settlement", call_id="open", amount_micro_usd=3)


@pytest.mark.parametrize(
    ("difference", "message"), [(-9, "count below zero"), (0, "zero correction")]
)
def test_a_correction_below_zero_or_without_a_change_is_rejected(
    db: sqlite3.Connection, difference: int, message: str
) -> None:
    fields = {"original_id": 5, "amount_micro_usd": difference}
    with pytest.raises(sqlite3.IntegrityError, match=message):
        _insert(db, "correction", fields, difference)


def test_repeated_corrections_cannot_make_a_month_count_below_zero(db: sqlite3.Connection) -> None:
    db.execute("BEGIN")
    db.execute("INSERT INTO entry_months VALUES (9, '2026-12', -3)")
    insert_entry(db, kind="correction", original_id=6, amount_micro_usd=-3)
    db.execute("INSERT INTO entry_months VALUES (10, '2026-12', -3)")
    with pytest.raises(sqlite3.IntegrityError, match="below zero"):
        insert_entry(db, kind="correction", original_id=6, amount_micro_usd=-3)


@pytest.mark.parametrize("kind", ["resume", "lift"])
def test_resume_and_lift_need_opening_spend_after_a_create_or_restore(
    path: Path, kind: str
) -> None:
    with raw(path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="need opening spend"):
            insert_entry(connection, kind=kind, reason="r")
        insert_entry(connection, kind="opening_spend", amount_micro_usd=0, daily_micro_usd=0)
        insert_entry(connection, kind=kind, reason="r")
        insert_entry(connection, kind="restore")
        with pytest.raises(sqlite3.IntegrityError, match="need opening spend"):
            insert_entry(connection, kind=kind, reason="r")


def test_opening_spend_needs_an_active_stop(db: sqlite3.Connection) -> None:
    insert_entry(db, kind="resume", reason="r")
    insert_entry(db, kind="block", reason="a block is not a stop")
    with pytest.raises(sqlite3.IntegrityError, match="needs an active stop"):
        insert_entry(db, kind="opening_spend", amount_micro_usd=0, daily_micro_usd=0)
    insert_entry(db, kind="stop", reason="r")
    insert_entry(db, kind="opening_spend", amount_micro_usd=0, daily_micro_usd=0)


def test_months_can_be_added_only_for_the_next_entry(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA foreign_keys = OFF")
    with pytest.raises(sqlite3.IntegrityError, match="next entry ID"):
        db.execute("INSERT INTO entry_months VALUES (10, '2026-12', 1)")


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-1", "202612", "2026-12-01"])
def test_an_invalid_month_is_rejected(db: sqlite3.Connection, month: str) -> None:
    db.execute("BEGIN")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("INSERT INTO entry_months VALUES (9, ?, 1)", (month,))


def test_months_without_an_entry_cannot_be_committed(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.execute("INSERT INTO entry_months VALUES (9, '2026-12', 1)")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE metadata SET mark = 'live'",
        "DELETE FROM metadata",
        "INSERT INTO metadata VALUES ('test', 1)",
        "REPLACE INTO metadata VALUES ('test', 1)",
        "UPDATE entries SET reason = 'other' WHERE id = 2",
        "DELETE FROM entries WHERE id = 7",
        "INSERT OR REPLACE INTO entries SELECT * FROM entries WHERE id = 2",
        "INSERT OR IGNORE INTO entries SELECT * FROM entries WHERE id = 2",
        "INSERT INTO entries SELECT * FROM entries WHERE id = 2"
        " ON CONFLICT (id) DO UPDATE SET reason = 'other'",
        "UPDATE entry_months SET amount_micro_usd = 4",
        "DELETE FROM entry_months",
        "INSERT INTO entry_months VALUES (6, '2026-11', 0)",
        "INSERT OR REPLACE INTO entry_months VALUES (6, '2026-12', 4)",
        "INSERT INTO entry_months VALUES (2, '2026-12', 0)",
    ],
)
def test_stored_rows_cannot_be_changed_deleted_or_replaced(
    db: sqlite3.Connection, statement: str
) -> None:
    tables = ("metadata", "entries", "entry_months")
    before = [db.execute(f"SELECT * FROM {table}").fetchall() for table in tables]
    with pytest.raises(sqlite3.IntegrityError, match="cannot|never replaced"):
        db.execute(statement)
    assert [db.execute(f"SELECT * FROM {table}").fetchall() for table in tables] == before


def test_uncommitted_months_cannot_be_replaced(db: sqlite3.Connection) -> None:
    db.execute("BEGIN")
    db.execute("INSERT INTO entry_months VALUES (9, '2026-12', 1)")
    with pytest.raises(sqlite3.IntegrityError, match="cannot change"):
        db.execute("INSERT OR REPLACE INTO entry_months VALUES (9, '2026-12', 2)")
