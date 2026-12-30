"""A test ledger, and raw SQL access that bypasses the ledger module."""

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from freelunch.ledger import Entry, Ledger, Mark, create_ledger, ledger_path, open_ledger
from tests.conftest import ControlledClock
from tests.worker import CRASH

if sys.platform == "win32":
    import _winapi


@contextmanager
def raw(path: Path) -> Iterator[sqlite3.Connection]:
    """A plain connection, as any other program would open the file."""
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    finally:
        connection.close()


def crash_during_a_write(path: str, now: str) -> None:
    """End this worker with unfinished changes in the ledger, and a journal to undo them."""
    with open_ledger(Path(path), ControlledClock(now)) as ledger, ledger.write() as writer:
        # A cache this small makes SQLite write unfinished changes into the ledger itself.
        ledger._connection.execute("PRAGMA cache_size = 1")
        for _ in range(100):
            writer.stop("x" * 1000)
        os._exit(CRASH)


def entries(path: Path, clock: ControlledClock) -> list[Entry]:
    with open_ledger(path, clock, read_only=True) as ledger:
        return ledger.entries()


def create_main(clock: ControlledClock, mark: Mark = Mark.TEST) -> Path:
    """The new ledger `main` in the data folder, stopped and blocked."""
    path = ledger_path("main")
    path.parent.mkdir()
    create_ledger(path, clock, mark)
    return path


def dangling_link(path: Path) -> None:
    """A link to nothing, which `exists` does not see and a move on Linux would replace."""
    target = Path("gone")
    target.mkdir()
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(path))  # A symlink would need extra rights.
    else:
        path.symlink_to(target)
    target.rmdir()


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
def path(tmp_path: Path, clock: ControlledClock) -> Path:
    """A new test ledger, which holds a create, a stop, and a block entry."""
    path = tmp_path / "main.db"
    create_ledger(path, clock, Mark.TEST)
    return path


@pytest.fixture
def ledger(path: Path, clock: ControlledClock) -> Iterator[Ledger]:
    with open_ledger(path, clock) as ledger:
        yield ledger
