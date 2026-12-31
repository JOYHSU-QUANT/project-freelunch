"""The progress and run log that a run leaves for the next one."""

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from freelunch.ledger import ledger_path
from freelunch.state import Event, Record, RunLog, StateError, open_run_log, state_path
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import raw
from tests.worker import CRASH, exit_code, start_worker

LATER = "2026-12-24T03:15:01.123456Z"
MAIL = "@".join(["ann", "example.com"])
CALL_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    return tmp_path / "main.db"


def _records(ledger: Path) -> list[Record]:
    with open_run_log(ledger, ControlledClock()) as log:
        return log.records()


def _change(ledger: Path, *statements: str) -> None:
    with raw(state_path(ledger)) as connection:
        for statement in statements:
            connection.execute(statement)


def _request(log: RunLog, step: int = 1) -> None:
    log.add(
        Event.REQUEST,
        step=step,
        detail="summarize the notes",
        models=("fake/small", "fake/large"),
        prompt_length=11,
        max_output_tokens=180,
    )


def test_a_run_keeps_every_field_of_its_records(ledger: Path, clock: ControlledClock) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        _request(log)
        clock.advance(seconds=1)
        log.add(
            Event.ANSWERED,
            next_item=1,
            step=1,
            detail="This is a fake reply.",
            models=("fake/small",),
            call_id=CALL_ID,
            cost_micro_usd=26,
            note="no usable cost: None",
            input_tokens=2,
            output_tokens=5,
        )
        log.add(Event.REJECTED, step=2, reason="call_limit", detail="too large")
        log.add(Event.END, reason="done")
        kept = log.records()
    assert kept == _records(ledger)
    assert kept == [
        Record(1, 1, Event.START, START, 0),
        Record(
            2,
            1,
            Event.REQUEST,
            START,
            0,
            step=1,
            detail="summarize the notes",
            models="fake/small, fake/large",
            prompt_length=11,
            max_output_tokens=180,
        ),
        Record(
            3,
            1,
            Event.ANSWERED,
            LATER,
            1,
            step=1,
            detail="This is a fake reply.",
            models="fake/small",
            call_id=CALL_ID,
            cost_micro_usd=26,
            note="no usable cost: None",
            input_tokens=2,
            output_tokens=5,
        ),
        Record(4, 1, Event.REJECTED, LATER, 1, step=2, reason="call_limit", detail="too large"),
        Record(5, 1, Event.END, LATER, 1, reason="done"),
    ]


def test_the_next_run_continues_from_the_recorded_progress(
    ledger: Path, clock: ControlledClock
) -> None:
    with open_run_log(ledger, clock) as log:
        assert log.next_item == 0
        log.start()
        log.add(Event.REJECTED, next_item=3)
        assert log.next_item == 3
    with open_run_log(ledger, clock) as log:
        assert log.next_item == 3
        log.start()
        log.add(Event.END)
        log.add(Event.END, next_item=0)
    assert [(record.run, record.next_item) for record in _records(ledger)] == [
        (1, 0),
        (1, 3),
        (3, 3),
        (3, 3),
        (3, 0),
    ]


@pytest.mark.parametrize("field", ["detail", "models", "note", "reason"])
def test_free_text_is_masked_escaped_and_cut(
    ledger: Path, clock: ControlledClock, field: str
) -> None:
    text = f"{MAIL}\n" + "x" * 1000
    values: dict[str, Any] = {field: (text,) if field == "models" else text}
    with open_run_log(ledger, clock) as log:
        log.start()
        log.add(Event.FAILED, **values)
        [_, record] = log.records()
    assert getattr(record, field) == ("[email]\\n" + "x" * 1000)[:500]
    assert MAIL.encode() not in state_path(ledger).read_bytes()


def _crash_after_a_request(ledger: str) -> None:
    with open_run_log(Path(ledger), ControlledClock()) as log:
        log.start()
        log.add(Event.REJECTED, next_item=2)
        _request(log, step=2)
        os._exit(CRASH)


def test_a_request_without_an_outcome_is_unknown_to_the_next_run(
    ledger: Path, clock: ControlledClock
) -> None:
    assert exit_code(start_worker(_crash_after_a_request, str(ledger))) == CRASH
    clock.advance(seconds=1)
    with open_run_log(ledger, clock) as log:
        log.start()
        assert log.next_item == 2  # So the agent may ask again.
        assert log.records()[3:] == [
            Record(4, 4, Event.START, LATER, 2),
            Record(5, 4, Event.UNKNOWN, LATER, 2),
        ]
    with open_run_log(ledger, clock) as log:
        log.start()
        assert log.records()[5:] == [Record(6, 6, Event.START, LATER, 2)]


def test_an_end_record_does_not_hide_a_request_without_an_outcome(
    ledger: Path, clock: ControlledClock
) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        _request(log)
        log.add(Event.END, reason="failed")
    with open_run_log(ledger, clock) as log:
        log.start()
        assert [record.event for record in log.records()[3:]] == [Event.START, Event.UNKNOWN]


def test_a_call_that_recovery_settled_is_unknown_once_with_its_cost(
    ledger: Path, clock: ControlledClock
) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        _request(log)
    with open_run_log(ledger, clock) as log:
        log.start([(CALL_ID, 1000), ("b", 5)])
        assert log.records()[2:] == [
            Record(3, 3, Event.START, START, 0),
            Record(4, 3, Event.UNKNOWN, START, 0, call_id=CALL_ID, cost_micro_usd=1000),
            Record(5, 3, Event.UNKNOWN, START, 0, call_id="b", cost_micro_usd=5),
        ]


def test_a_run_needs_its_start_record_first(ledger: Path, clock: ControlledClock) -> None:
    with open_run_log(ledger, clock) as log:
        with pytest.raises(StateError, match="no start record"):
            log.add(Event.END)
        assert log.records() == []


@pytest.mark.parametrize(
    "values",
    [
        {"next_item": -1},
        {"step": 0},
        {"cost_micro_usd": -1},
        {"prompt_length": -1},
        {"input_tokens": 2**63},
        {"input_tokens": "many"},
        {"output_tokens": object()},
    ],
    ids=["progress", "step", "cost", "prompt", "too-large", "text", "object"],
)
def test_a_record_that_cannot_be_saved_leaves_no_record_or_progress(
    ledger: Path, clock: ControlledClock, values: dict[str, Any]
) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        with pytest.raises(StateError):
            log.add(Event.ANSWERED, **{"next_item": 1, **values})
        assert log.next_item == 0
        assert len(log.records()) == 1
        log.add(Event.END)  # The failed transaction is over.
    assert [record.event for record in _records(ledger)] == [Event.START, Event.END]


def test_a_start_that_cannot_be_saved_starts_nothing(ledger: Path, clock: ControlledClock) -> None:
    with open_run_log(ledger, clock) as log:
        with pytest.raises(StateError):
            log.start([("a", 1), ("b", -1)])
        assert log.records() == []
        with pytest.raises(StateError, match="no start record"):
            log.add(Event.END)


def test_a_failed_commit_saves_neither_the_record_nor_the_progress(
    ledger: Path, clock: ControlledClock
) -> None:
    class FailingConnection(sqlite3.Connection):
        full = False

        def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
            if self.full and sql == "COMMIT":
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)

    with open_run_log(ledger, clock, connection_type=FailingConnection) as log:
        log.start()
        FailingConnection.full = True
        with pytest.raises(StateError, match="disk is full"):
            log.add(Event.ANSWERED, next_item=1)
        assert log.next_item == 0
    assert [record.next_item for record in _records(ledger)] == [0]


def test_a_saved_record_survives_a_power_failure(ledger: Path, clock: ControlledClock) -> None:
    settings: list[object] = []

    class Watched(sqlite3.Connection):
        def close(self) -> None:
            for name in ("synchronous", "journal_mode"):
                settings.extend(self.execute(f"PRAGMA {name}").fetchone())
            super().close()

    with open_run_log(ledger, clock):
        pass
    _change(ledger, "PRAGMA journal_mode = WAL")
    with open_run_log(ledger, clock, connection_type=Watched):
        pass
    assert settings == [3, "delete"]  # EXTRA also flushes the folder once the journal is gone.


def test_a_locked_file_is_refused_after_a_bounded_wait(
    ledger: Path, clock: ControlledClock
) -> None:
    with open_run_log(ledger, clock, busy_seconds=0) as log:
        log.start()
        with raw(state_path(ledger)) as other:
            other.execute("BEGIN IMMEDIATE")
            with pytest.raises(StateError, match="locked"):
                log.add(Event.END)


def test_a_file_that_cannot_be_opened_is_refused_with_its_path(clock: ControlledClock) -> None:
    ledger = ledger_path("main")  # The folder is missing.
    with pytest.raises(StateError, match="cannot open .*main.state.db"):
        with open_run_log(ledger, clock):
            pass


@pytest.mark.parametrize(
    "values",
    [
        {"detail": 5},
        {"note": b"x"},
        {"models": (None,)},
        {"call_id": "\ud800"},
    ],
    ids=["detail", "note", "model", "call-id"],
)
def test_text_that_cannot_be_kept_is_a_failed_record(
    ledger: Path, clock: ControlledClock, values: dict[str, Any]
) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        with pytest.raises(StateError):
            log.add(Event.ANSWERED, next_item=1, **values)
        assert log.next_item == 0
        assert len(log.records()) == 1


def test_a_long_list_of_models_is_cut_as_one_text(ledger: Path, clock: ControlledClock) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
        log.add(Event.REQUEST, models=("fake/small",) * 100)
        assert log.records()[1].models == ", ".join(["fake/small"] * 100)[:500]


def test_a_journal_without_its_file_is_kept(ledger: Path, clock: ControlledClock) -> None:
    journal = ledger.with_name("main.state.db-journal")
    journal.write_bytes(b"undo")
    with pytest.raises(StateError, match="main.state.db-journal is left without its file"):
        with open_run_log(ledger, clock):
            pass
    assert journal.read_bytes() == b"undo"
    assert not state_path(ledger).exists()


def test_a_journal_beside_its_file_is_left_to_sqlite(ledger: Path, clock: ControlledClock) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
    ledger.with_name("main.state.db-journal").touch()
    assert len(_records(ledger)) == 1


def _not_a_database(ledger: Path) -> None:
    state_path(ledger).write_bytes(b"not a database" * 100)


def _other_schema(ledger: Path) -> None:
    _change(ledger, "DROP TRIGGER records_no_update")


def _other_database_with_a_wal(ledger: Path) -> None:
    state_path(ledger).unlink()
    _change(ledger, "PRAGMA journal_mode = WAL", "CREATE TABLE other (x)")


def _damaged_rows(ledger: Path) -> None:
    _change(
        ledger,
        "PRAGMA ignore_check_constraints = ON",
        "INSERT INTO records (id, run, event, written_at, next_item) VALUES (2, 1, 'x', '', 0)",
    )


def _damaged_text(ledger: Path) -> None:
    _change(
        ledger,
        "INSERT INTO records (id, run, event, written_at, next_item, detail)"
        " VALUES (2, 1, 'end', '', 0, CAST(x'ff' AS TEXT))",
    )


def _damaged_schema(ledger: Path) -> None:
    path = state_path(ledger)
    path.write_bytes(path.read_bytes().replace(b"records_no_update", b"records_no\xffupdate", 1))


@pytest.mark.parametrize(
    "damage",
    [
        _not_a_database,
        _other_database_with_a_wal,
        _other_schema,
        _damaged_rows,
        _damaged_text,
        _damaged_schema,
    ],
)
def test_a_damaged_file_is_refused_and_left_as_it_is(
    ledger: Path, clock: ControlledClock, damage: Callable[[Path], None]
) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
    damage(ledger)
    before = state_path(ledger).read_bytes()
    with pytest.raises(StateError, match="cannot use .*main.state.db"):
        with open_run_log(ledger, clock):
            pass
    assert state_path(ledger).read_bytes() == before


def test_an_empty_file_that_a_crash_left_becomes_a_new_log(
    ledger: Path, clock: ControlledClock
) -> None:
    state_path(ledger).touch()
    with open_run_log(ledger, clock) as log:
        log.start()
    assert len(_records(ledger)) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE records SET next_item = 9",
        "DELETE FROM records",
        "INSERT OR REPLACE INTO records (id, run, event, written_at, next_item)"
        " VALUES (1, 1, 'start', '', 9)",
        "INSERT INTO records (id, run, event, written_at, next_item) VALUES (3, 1, 'end', '', 9)",
        "INSERT INTO records (id, run, event, written_at, next_item) VALUES (2, 2, 'end', '', 9)",
        "INSERT INTO records (id, run, event, written_at, next_item) VALUES (2, 1, 'start', '', 9)",
    ],
)
def test_saved_records_never_change(ledger: Path, clock: ControlledClock, statement: str) -> None:
    with open_run_log(ledger, clock) as log:
        log.start()
    before = _records(ledger)
    with pytest.raises(sqlite3.IntegrityError):
        _change(ledger, statement)
    assert _records(ledger) == before


def test_the_file_has_its_own_name_beside_the_ledger() -> None:
    assert state_path(ledger_path("main")) == Path("data/main.state.db")
