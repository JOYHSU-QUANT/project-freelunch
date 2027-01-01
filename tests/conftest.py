"""Guards for the whole test session, and a private working directory and clock for each test."""

import ipaddress
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

_LOOPBACK_NAMES = {"localhost"}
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


class TickingClock(ControlledClock):
    """A clock that gives a later time whenever it is read, so each transaction has its own."""

    def now(self) -> datetime:
        self.advance(seconds=1)
        return super().now()


class Stopwatch:
    """Elapsed time that moves only when a test moves it, from a start other than zero."""

    def __init__(self) -> None:
        self.time = 5000.0

    def seconds(self) -> float:
        return self.time


class NetworkBlockedError(RuntimeError):
    """A test tried to reach a host other than loopback."""


def _is_loopback(host: object) -> bool:
    if host is None:  # getaddrinfo(None, port) resolves to loopback.
        return True
    if isinstance(host, bytes):
        host = host.decode()
    if not isinstance(host, str):
        return False
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _host(address: Any) -> Any:
    return address[0] if isinstance(address, tuple) else address


def _check(family: int, address: Any) -> None:
    if family not in (socket.AF_INET, socket.AF_INET6):
        return
    if not _is_loopback(_host(address)):
        raise NetworkBlockedError(f"tests may not connect to {_host(address)!r}")


def _guard_lookup(real: Any) -> Any:
    def guarded(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_loopback(_host(host)):  # getnameinfo takes an address, not a host.
            raise NetworkBlockedError(f"tests may not look up {_host(host)!r}")
        return real(host, *args, **kwargs)

    return guarded


def install_network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block every host except loopback. `tests/worker.py` also calls it in each child."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_sendto = socket.socket.sendto

    def connect(self: socket.socket, address: Any) -> None:
        _check(self.family, address)
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        _check(self.family, address)
        return real_connect_ex(self, address)

    def sendto(self: socket.socket, *args: Any) -> int:
        _check(self.family, args[-1])
        return real_sendto(self, *args)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    if hasattr(socket.socket, "sendmsg"):  # not on Windows
        real_sendmsg = socket.socket.sendmsg

        # sendmsg takes its arguments by position only; the address is the fourth.
        def sendmsg(self: socket.socket, *args: Any) -> int:
            if len(args) >= 4:
                _check(self.family, args[3])
            return int(real_sendmsg(self, *args))

        monkeypatch.setattr(socket.socket, "sendmsg", sendmsg)
    # Its own methods are not patched, unlike those of its subclass socket.socket.
    monkeypatch.setattr(socket, "SocketType", socket.socket)
    for name in (
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getnameinfo",
    ):
        monkeypatch.setattr(socket, name, _guard_lookup(getattr(socket, name)))
    if sys.platform == "win32":
        # asyncio's default event loop on Windows connects and sends without the socket module.
        from asyncio.windows_events import IocpProactor

        real_async_connect = IocpProactor.connect
        real_async_sendto = IocpProactor.sendto

        def async_connect(self: IocpProactor, conn: socket.socket, address: Any) -> Any:
            _check(conn.family, address)
            return real_async_connect(self, conn, address)

        def async_sendto(
            self: IocpProactor, conn: socket.socket, buf: Any, flags: int = 0, addr: Any = None
        ) -> Any:
            _check(conn.family, addr)
            return real_async_sendto(self, conn, buf, flags, addr)

        monkeypatch.setattr(IocpProactor, "connect", async_connect)
        monkeypatch.setattr(IocpProactor, "sendto", async_sendto)


def pin_coverage_file(rootpath: Path) -> None:
    """Point coverage at the repo root, replacing any value already set."""
    # Coverage resolves a relative data file against each process's working directory,
    # so spawned workers in a test's temporary directory would write data that is never
    # combined. Pin it to the repo root before any test changes directory.
    os.environ["COVERAGE_FILE"] = str(rootpath / ".coverage")


def remove_unwritten_reports(rootpath: Path, junit: str | None, coverage: bool) -> None:
    """Delete each report this run will not rewrite, so the checks never read an old one."""
    if junit is None or Path(junit).resolve() != (rootpath / ".pytest-results.xml").resolve():
        (rootpath / ".pytest-results.xml").unlink(missing_ok=True)
    if not coverage:
        (rootpath / ".coverage").unlink(missing_ok=True)


def run_inner_pytest(project: Path, test: str, *options: str) -> subprocess.CompletedProcess[str]:
    """Run one test file in a separate project with the real settings, conftest, and workers."""
    here = Path(__file__).resolve().parent
    tests = project / "tests"
    tests.mkdir()
    shutil.copy(here.parent / "pyproject.toml", project)
    for name in ("__init__.py", "conftest.py", "worker.py"):
        shutil.copy(here / name, tests)
    (tests / "test_inner.py").write_text(test, encoding="utf-8")
    # This run's own coverage and pytest variables would point the inner run back at it.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV", "PYTEST"))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *options],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


_session_patch = pytest.MonkeyPatch()


def pytest_configure(config: pytest.Config) -> None:
    pin_coverage_file(config.rootpath)
    remove_unwritten_reports(
        config.rootpath,
        getattr(config.option, "xmlpath", None),
        bool(getattr(config.option, "cov_source", None)) and not config.option.no_cov,
    )
    # Installed here, not in a fixture, so collection and fixtures of every scope are guarded.
    install_network_guard(_session_patch)


def pytest_unconfigure(config: pytest.Config) -> None:
    _session_patch.undo()


@pytest.fixture(autouse=True)
def _private_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


@pytest.fixture(autouse=True)
def _every_worker_is_checked() -> Iterator[None]:
    from tests.worker import fail_for_unchecked_workers  # It imports this module.

    yield
    fail_for_unchecked_workers()


@pytest.fixture
def clock() -> ControlledClock:
    return ControlledClock()


@pytest.fixture
def stopwatch() -> Stopwatch:
    return Stopwatch()
