"""Saving the cost of a call whose settlement could not be written."""

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from freelunch.ledger import (
    SavedLine,
    UnreadableLedgerError,
    UnrecordedCost,
    UnrecordedLine,
    has_unrecorded_costs,
    read_unrecorded_costs,
    save_unrecorded_cost,
)
from tests.conftest import START
from tests.ledger.conftest import dangling_link

COST = UnrecordedCost("a", 12, START, "no usable cost: None")
TEXT = (
    b'{"call_id": "a", "cost_micro_usd": 12, "reserved_at": "2026-12-24T03:15:00.123456Z",'
    b' "reason": "no usable cost: None"}'
)


def _line(text: bytes) -> bytes:
    return hashlib.sha256(text).hexdigest().encode() + b" " + text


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
    line = _line(TEXT) + b"\n"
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
    assert (save_unrecorded_cost.__kwdefaults__ or {})["sync"] is os.fsync


def test_a_failed_flush_is_an_error(tmp_path: Path) -> None:
    def sync(descriptor: int) -> None:
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        save_unrecorded_cost(tmp_path / "main.db", COST, sync=sync)


def _read(tmp_path: Path, content: bytes) -> list[SavedLine]:
    (tmp_path / "main.db.unrecorded").write_bytes(content)
    return read_unrecorded_costs(tmp_path / "main.db")


def test_saved_costs_are_read_back_as_they_were(tmp_path: Path) -> None:
    ledger = tmp_path / "main.db"
    costs = [COST, UnrecordedCost("b", 2**70, START), UnrecordedCost("\u5b57", 0, START)]
    for cost in costs:
        save_unrecorded_cost(ledger, cost)
    lines = read_unrecorded_costs(ledger)
    assert [line.cost for line in lines] == costs
    assert [line.line.number for line in lines] == [1, 2, 3]


def test_a_line_is_named_by_its_file_its_number_and_the_hash_of_its_bytes(tmp_path: Path) -> None:
    [first, second] = _read(tmp_path, b"cut off\n" + _line(TEXT) + b"\n")
    assert first == SavedLine(
        UnrecordedLine("main.db.unrecorded", 1, hashlib.sha256(b"cut off").hexdigest()),
        b"cut off",
        None,
    )
    assert second.line.sha256 == hashlib.sha256(_line(TEXT)).hexdigest()
    assert second.cost == COST


def test_a_last_line_without_a_newline_is_read_and_an_empty_file_has_no_lines(
    tmp_path: Path,
) -> None:
    assert [line.cost for line in _read(tmp_path, _line(TEXT))] == [COST]
    assert [line.cost for line in _read(tmp_path, b"\n" + _line(TEXT))] == [None, COST]
    assert _read(tmp_path, b"") == []


def test_only_a_newline_ends_a_line(tmp_path: Path) -> None:
    lines = _read(tmp_path, b"cut\roff\x0c\r\n" + _line(TEXT) + b"\n")
    assert [(line.line.number, line.text) for line in lines] == [
        (1, b"cut\roff\x0c\r"),
        (2, _line(TEXT)),
    ]


@pytest.mark.parametrize("length", range(0, len(_line(TEXT)), 20))
def test_a_line_cut_off_anywhere_is_damaged(tmp_path: Path, length: int) -> None:
    [line] = _read(tmp_path, _line(TEXT)[:length] + b"\n")
    assert line.cost is None


@pytest.mark.parametrize(
    "change",
    [
        {"call_id": None},
        {"call_id": " "},
        {"call_id": "\ud800"},
        {"cost_micro_usd": -1},
        {"cost_micro_usd": 1.0},
        {"cost_micro_usd": True},
        {"reserved_at": 5},
        {"reason": ""},
        {"reason": ["a"]},
    ],
)
def test_a_line_with_values_the_ledger_cannot_store_is_damaged(
    tmp_path: Path, change: dict[str, object]
) -> None:
    [line] = _read(tmp_path, _line(json.dumps(json.loads(TEXT) | change).encode()))
    assert line.cost is None


def test_a_line_that_was_changed_is_damaged(tmp_path: Path) -> None:
    changed = _line(TEXT).replace(b": 12,", b": 13,")
    assert changed != _line(TEXT)
    [line] = _read(tmp_path, changed)
    assert line.cost is None


@pytest.mark.parametrize("text", [b"{}", b"[]", b"not JSON", b"[" * 200_000])
def test_a_line_with_a_valid_checksum_and_other_content_is_damaged(
    tmp_path: Path, text: bytes
) -> None:
    [line] = _read(tmp_path, _line(text))
    assert line.cost is None


def test_a_file_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(UnreadableLedgerError, match="cannot read"):
        read_unrecorded_costs(tmp_path / "main.db")


@pytest.mark.parametrize("make", [Path.mkdir, dangling_link])
def test_only_a_regular_file_is_read(tmp_path: Path, make: Callable[[Path], None]) -> None:
    make(tmp_path / "main.db.unrecorded")
    with pytest.raises(UnreadableLedgerError, match="it is not a regular file"):
        read_unrecorded_costs(tmp_path / "main.db")
