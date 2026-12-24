"""Guards for the whole test session, and a private working directory for each test."""

import ipaddress
import os
import socket
import sys
from pathlib import Path
from typing import Any

import pytest

_LOOPBACK_NAMES = {"localhost"}

# The only skips docs/testing.md allows: a platform that lacks a feature, anywhere,
# and a missing tool, only outside CI.
PLATFORM_SKIPS = frozenset({"Windows has no socket.sendmsg"})
LOCAL_TOOL_SKIPS = frozenset({"gitleaks is not installed"})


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


def _check(family: int, address: Any) -> None:
    if family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = address[0] if isinstance(address, tuple) else address
    if not _is_loopback(host):
        raise NetworkBlockedError(f"tests may not connect to {host!r}")


def _guard_lookup(real: Any) -> Any:
    def guarded(host: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_loopback(host):
            raise NetworkBlockedError(f"tests may not look up {host!r}")
        return real(host, *args, **kwargs)

    return guarded


def _install_network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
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
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        monkeypatch.setattr(socket, name, _guard_lookup(getattr(socket, name)))


def pin_coverage_file(rootpath: Path) -> None:
    """Point coverage at the repo root, replacing any value already set."""
    # Coverage resolves a relative data file against each process's working directory,
    # so spawned workers in a test's temporary directory would write data that is never
    # combined. Pin it to the repo root before any test changes directory.
    os.environ["COVERAGE_FILE"] = str(rootpath / ".coverage")


def in_ci() -> bool:
    return os.environ.get("CI", "").lower() in ("true", "1")


def disallowed_skips(reasons: list[str], ci: bool) -> list[str]:
    """The skip reasons that docs/testing.md does not allow."""
    allowed = PLATFORM_SKIPS if ci else PLATFORM_SKIPS | LOCAL_TOOL_SKIPS
    return [reason for reason in reasons if reason not in allowed]


def _skip_reason(report: pytest.TestReport) -> str:
    if hasattr(report, "wasxfail"):
        return f"xfail: {report.wasxfail}"
    longrepr = report.longrepr
    if isinstance(longrepr, tuple):
        return str(longrepr[2]).removeprefix("Skipped: ")
    return str(longrepr)


_session_patch = pytest.MonkeyPatch()
_skip_reasons: list[str] = []


def pytest_configure(config: pytest.Config) -> None:
    pin_coverage_file(config.rootpath)
    # Installed here, not in a fixture, so collection and fixtures of every scope are guarded.
    _install_network_guard(_session_patch)


def pytest_unconfigure(config: pytest.Config) -> None:
    _session_patch.undo()


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.skipped:
        _skip_reasons.append(_skip_reason(report))


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    disallowed = disallowed_skips(_skip_reasons, in_ci())
    if disallowed:
        for reason in disallowed:
            print(f"\nskip not allowed by docs/testing.md: {reason}", file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def _private_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
