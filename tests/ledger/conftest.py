"""A controlled clock, a test ledger, and raw SQL access that bypasses the ledger module."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from freelunch.ledger import Ledger, Mark, create_ledger, open_ledger

START = "2026-12-24T03:15:00.123456Z"


class ControlledClock:
    """A clock that moves only when a test moves it."""

    def __init__(self, text: str = START) -> None:
        self.time = datetime.fromisoformat(text)

    def now(self) -> datetime:
        return self.time

    def set(self, text: str) -> None:
        self.time = datetime.fromisoformat(text)

    def advance(self, **delta: float) -> None:
        self.time += timedelta(**delta)


@contextmanager
def raw(path: Path) -> Iterator[sqlite3.Connection]:
    """A plain connection, as any other program would open the file."""
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    finally:
        connection.close()


def insert_entry(connection: sqlite3.Connection, **fields: Any) -> int:
    """Insert one entry with plain SQL, numbered and timed as the next one unless given."""
    [next_id, latest] = connection.execute(
        "SELECT max(id) + 1, max(written_at) FROM entries"
    ).fetchone()
    fields = {"id": next_id, "written_at": latest} | fields
    connection.execute(
        f"INSERT INTO entries ({', '.join(fields)}) VALUES (:{', :'.join(fields)})", fields
    )
    return int(fields["id"])


@pytest.fixture
def clock() -> ControlledClock:
    return ControlledClock()


@pytest.fixture
def path(tmp_path: Path, clock: ControlledClock) -> Path:
    """A new test ledger, which holds a create, a stop, and a block entry."""
    path = tmp_path / "main.db"
    create_ledger(path, clock, Mark.TEST)
    return path


@pytest.fixture
def ledger(path: Path, clock: ControlledClock) -> Iterator[Ledger]:
    with open_ledger(path, clock) as ledger:
        yield ledger
