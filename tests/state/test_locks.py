"""The locks that keep runs and admin commands apart."""

import os
from pathlib import Path

import pytest

from freelunch.state import LockHeldError, hold_lock, run_lock
from tests.worker import CRASH, exit_code, start_worker


def _is_refused(path: str) -> None:
    with pytest.raises(LockHeldError, match="in use"), hold_lock(Path(path), "in use"):
        pass


def _can_lock(path: str) -> None:
    with hold_lock(Path(path), "in use"):
        pass


def _crash_holding(path: str) -> None:
    with hold_lock(Path(path), "in use"):
        os._exit(CRASH)


def test_another_process_is_refused_until_the_lock_is_released(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with hold_lock(path, "in use"):
        assert exit_code(start_worker(_is_refused, str(path))) == 0
    assert exit_code(start_worker(_can_lock, str(path))) == 0


def test_the_same_process_is_refused_as_well(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with hold_lock(path, "in use"):
        _is_refused(str(path))
    _can_lock(str(path))


def test_an_error_while_holding_the_lock_releases_it(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    with pytest.raises(RuntimeError, match="failed"), hold_lock(path, "in use"):
        raise RuntimeError("failed")
    _can_lock(str(path))


def test_a_crash_releases_the_lock_and_leaves_its_file(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    assert exit_code(start_worker(_crash_holding, str(path))) == CRASH
    assert path.exists()
    _can_lock(str(path))


def test_a_lock_file_that_cannot_be_opened_is_not_reported_as_held(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError), hold_lock(tmp_path / "missing" / "x.lock", "in use"):
        pass


def test_the_run_lock_uses_only_its_own_file_beside_the_ledger(tmp_path: Path) -> None:
    ledger = tmp_path / "main.db"
    with run_lock(ledger):
        assert [file.name for file in tmp_path.iterdir()] == ["main.db.lock"]
        with (
            pytest.raises(LockHeldError, match="a run or an admin command is active"),
            run_lock(ledger),
        ):
            pass
    assert (tmp_path / "main.db.lock").exists()
