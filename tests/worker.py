"""The one entry point for tests that run code in a child process.

A spawned child does not load `tests/conftest.py` by itself, so it starts without the
network guard. The first thing `start_worker` sends to the child installs it, before the
child imports the test's own module, so that module cannot keep an unguarded copy of a
socket function.
"""

import contextlib
import multiprocessing
from collections.abc import Callable
from multiprocessing.context import SpawnProcess
from typing import Any

import pytest

from tests.conftest import install_network_guard

CONTEXT = multiprocessing.get_context("spawn")
CRASH = 70  # For `os._exit` in a crash test. `exit_code` gives 0 and 1 another meaning.

# Every worker whose exit code no test has read yet, with its arguments. On Linux a lock,
# event, or barrier is removed with the parent's last reference, and a child still starting
# could no longer open it. A started process drops its arguments, so this keeps them.
_UNCHECKED: dict[SpawnProcess, tuple[Any, ...]] = {}


def _install_guard() -> None:
    install_network_guard(pytest.MonkeyPatch())


class _Guard:
    """Installs the guard in the process that unpickles it."""

    def __reduce__(self) -> tuple[Callable[[], None], tuple[()]]:
        return _install_guard, ()


def _run(_guard: None, target: Callable[..., None], args: tuple[Any, ...]) -> None:
    try:
        target(*args)
    except SystemExit as error:
        # multiprocessing would end the worker with this code, and 0 would look like success.
        raise RuntimeError(f"the target called sys.exit({error.code!r})") from error


def start_worker(target: Callable[..., None], *args: Any) -> SpawnProcess:
    """Run `target(*args)` in a guarded child process, then read its result with `exit_code`.

    `target` must be a module-level function that raises on failure. Its return value is lost,
    so mypy rejects one that returns anything, such as a flag or a coroutine.
    """
    # Arguments are unpickled in order, so the guard must come first.
    process = CONTEXT.Process(target=_run, args=(_Guard(), target, args), daemon=True)
    process.start()
    _UNCHECKED[process] = args
    return process


def _kill(process: SpawnProcess) -> None:
    process.kill()
    process.join(30)


def exit_code(process: SpawnProcess, timeout: float = 30) -> int:
    """Wait for a worker to end: 0 if its target returned, 1 if it raised.

    A code given to `os._exit` comes back as is, so a crash test needs one other than 0 or 1.
    An error in a thread the target started does not change the code.
    """
    process.join(timeout)
    _UNCHECKED.pop(process, None)
    if process.exitcode is None:
        _kill(process)
        raise TimeoutError(f"the worker was still running after {timeout} seconds")
    return process.exitcode


def fail_for_unchecked_workers() -> None:
    """Fail the test if it never read a worker's exit code, which would hide a crash or hang."""
    unchecked = list(_UNCHECKED)
    # Cleared first, so an error below cannot blame the next test for these workers.
    _UNCHECKED.clear()
    for process in unchecked:
        with contextlib.suppress(ValueError):  # The test closed it, so it has ended.
            _kill(process)
    if unchecked:
        names = ", ".join(process.name for process in unchecked)
        pytest.fail(f"the test never read the exit code of {names}; call exit_code")
