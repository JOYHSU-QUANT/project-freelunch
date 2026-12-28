"""The one entry point for tests that run code in a child process.

A spawned child does not load `tests/conftest.py` by itself, so it starts without the
network guard. The first thing `start_worker` sends to the child installs it, before the
child imports the test's own module, so that module cannot keep an unguarded copy of a
socket function.
"""

import multiprocessing
from collections.abc import Callable
from multiprocessing.context import SpawnProcess
from typing import Any
from weakref import WeakKeyDictionary

import pytest

from tests.conftest import install_network_guard

CONTEXT = multiprocessing.get_context("spawn")

# On Linux a lock, event, or barrier is removed with the parent's last reference, and a child
# still starting could no longer open it. A started process drops its arguments, so keep them.
_ARGS: WeakKeyDictionary[SpawnProcess, tuple[Any, ...]] = WeakKeyDictionary()


def _install_guard() -> None:
    install_network_guard(pytest.MonkeyPatch())


class _Guard:
    """Installs the guard in the process that unpickles it."""

    def __reduce__(self) -> tuple[Callable[[], None], tuple[()]]:
        return _install_guard, ()


def _run(_guard: None, target: Callable[..., object], args: tuple[Any, ...]) -> None:
    target(*args)


def start_worker(target: Callable[..., object], *args: Any) -> SpawnProcess:
    """Run `target(*args)` in a guarded child process. `target` must be a module-level function."""
    # Arguments are unpickled in order, so the guard must come first.
    process = CONTEXT.Process(target=_run, args=(_Guard(), target, args), daemon=True)
    _ARGS[process] = args
    process.start()
    return process


def exit_code(process: SpawnProcess, timeout: float = 30) -> int:
    """Wait for a worker to end: 0 if its target returned, 1 if it raised."""
    process.join(timeout)
    if process.exitcode is None:
        process.kill()
        process.join(30)
        raise TimeoutError(f"the worker was still running after {timeout} seconds")
    return process.exitcode
