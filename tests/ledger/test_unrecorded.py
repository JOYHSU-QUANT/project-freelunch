"""Saving the cost of a call whose settlement could not be written."""

import hashlib
import os
from pathlib import Path

import pytest

from freelunch.ledger import (
    UnreadableLedgerError,
    UnrecordedCost,
    has_unrecorded_costs,
    save_unrecorded_cost,
)
from tests.conftest import START
from tests.ledger.conftest import dangling_link

COST = UnrecordedCost("a", 12, START, "no usable cost: None")
TEXT = (
    b'{"call_id": "a", "cost_micro_usd": 12, "reserved_at": "2026-12-24T03:15:00.123456Z",'
    b' "reason": "no usable cost: None"}'
)


def test_only_a_missing_file_means_no_unrecorded_costs(tmp_path: Path) -> None:
    def fail(path: Path) -> None:
        raise PermissionError(13, "denied")

    ledger = tmp_path / "main.db"
    assert not has_unrecorded_costs(ledger)
    with pytest.raises(UnreadableLedgerError, match="cannot check .*denied"):
        has_unrecorded_costs(ledger, look=fail)
    save_unrecorded_cost(ledger, COST)
    assert has_unrecorded_costs(ledger)


def test_a_link_to_nothing_counts_as_an_unrecorded_cost(tmp_path: Path) -> None:
    dangling_link(tmp_path / "main.db.unrecorded")
    assert has_unrecorded_costs(tmp_path / "main.db")


def test_a_line_holds_the_checksum_and_the_call(tmp_path: Path) -> None:
    save_unrecorded_cost(tmp_path / "main.db", COST)
    line = hashlib.sha256(TEXT).hexdigest().encode() + b" " + TEXT + b"\n"
    assert (tmp_path / "main.db.unrecorded").read_bytes() == line


def test_a_later_line_keeps_the_earlier_ones(tmp_path: Path) -> None:
    file = tmp_path / "main.db.unrecorded"
    save_unrecorded_cost(tmp_path / "main.db", COST)
    before = file.read_bytes()
    save_unrecorded_cost(tmp_path / "main.db", UnrecordedCost("b", 3, START))
    assert file.read_bytes().startswith(before)
    assert len(file.read_bytes().splitlines()) == 2


def test_a_line_after_an_incomplete_one_stays_whole(tmp_path: Path) -> None:
    file = tmp_path / "main.db.unrecorded"
    file.write_bytes(b"cut off")
    save_unrecorded_cost(tmp_path / "main.db", COST)
    [incomplete, line] = file.read_bytes().splitlines()
    assert incomplete == b"cut off"
    assert line.endswith(b" " + TEXT)


def test_the_whole_line_is_flushed_to_disk_before_returning(tmp_path: Path) -> None:
    file = tmp_path / "main.db.unrecorded"
    flushed = []

    def sync(descriptor: int) -> None:
        flushed.append((os.fstat(descriptor).st_ino, file.read_bytes().endswith(TEXT + b"\n")))

    save_unrecorded_cost(tmp_path / "main.db", COST, sync=sync)
    folder = [(tmp_path.stat().st_ino, True)] if os.name == "posix" else []
    assert flushed == [(file.stat().st_ino, True), *folder]


def test_a_failed_flush_is_an_error(tmp_path: Path) -> None:
    def sync(descriptor: int) -> None:
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        save_unrecorded_cost(tmp_path / "main.db", COST, sync=sync)
