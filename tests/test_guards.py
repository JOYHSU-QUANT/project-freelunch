"""The guards in tests/conftest.py that every test relies on."""

import asyncio
import os
import socket
import sys
import threading
from collections.abc import Callable
from multiprocessing.synchronize import Event
from pathlib import Path
from socket import getaddrinfo

import pytest

from tests.conftest import (
    NetworkBlockedError,
    pin_coverage_file,
    remove_unwritten_reports,
    run_inner_pytest,
)
from tests.worker import CONTEXT, exit_code, fail_for_unchecked_workers, start_worker

# 192.0.2.1 is reserved for documentation (RFC 5737), so it is never a real server.
UNROUTABLE = "192.0.2.1"
SENDMSG = "sendmsg"


def test_connection_to_a_remote_address_is_blocked() -> None:
    with pytest.raises(NetworkBlockedError):
        socket.create_connection((UNROUTABLE, 443), timeout=1)


def test_connect_ex_to_a_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.connect_ex((UNROUTABLE, 443))


@pytest.mark.parametrize(
    "lookup",
    [
        lambda: socket.getaddrinfo("example.com", 443),
        lambda: socket.gethostbyname("example.com"),
        lambda: socket.gethostbyname_ex("example.com"),
        lambda: socket.gethostbyaddr(UNROUTABLE),
        lambda: socket.getnameinfo((UNROUTABLE, 53), 0),
    ],
    ids=["getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"],
)
def test_remote_name_lookup_is_blocked(lookup: Callable[[], object]) -> None:
    with pytest.raises(NetworkBlockedError):
        lookup()


def test_loopback_name_lookup_is_allowed() -> None:
    assert socket.gethostbyname("localhost").startswith("127.")
    assert socket.getnameinfo(("127.0.0.1", 80), socket.NI_NUMERICHOST)[0] == "127.0.0.1"


def test_socket_type_is_the_guarded_socket_class() -> None:
    assert vars(socket)["SocketType"] is socket.socket


def test_udp_send_to_a_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.sendto(b"x", (UNROUTABLE, 53))


@pytest.mark.skipif(not hasattr(socket.socket, SENDMSG), reason="Windows has no socket.sendmsg")
def test_udp_sendmsg_to_a_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError):
            # By name: the Windows type stubs have no sendmsg.
            getattr(sock, SENDMSG)([b"x"], [], 0, (UNROUTABLE, 53))


def test_asyncio_connection_to_a_remote_address_is_blocked() -> None:
    async def connect(sock: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(loop.sock_connect(sock, (UNROUTABLE, 443)), timeout=1)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setblocking(False)
        with pytest.raises(NetworkBlockedError):
            asyncio.run(connect(sock))


def test_asyncio_udp_send_to_a_remote_address_is_blocked() -> None:
    async def send(sock: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(loop.sock_sendto(sock, b"x", (UNROUTABLE, 53)), timeout=1)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        with pytest.raises(NetworkBlockedError):
            asyncio.run(send(sock))


def test_asyncio_loopback_traffic_is_allowed() -> None:
    async def exchange() -> bytes:
        loop = asyncio.get_running_loop()
        with (
            socket.create_server(("127.0.0.1", 0)) as server,
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
        ):
            client.setblocking(False)
            await loop.sock_connect(client, server.getsockname())
            receiver.bind(("127.0.0.1", 0))
            receiver.setblocking(False)
            sender.setblocking(False)
            await loop.sock_sendto(sender, b"x", receiver.getsockname())
            return await loop.sock_recv(receiver, 1)

    assert asyncio.run(asyncio.wait_for(exchange(), timeout=5)) == b"x"


def test_udp_send_to_loopback_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            assert sender.sendto(b"x", receiver.getsockname()) == 1


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_connections_are_allowed(host: str) -> None:
    accepted: list[bool] = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)

        def accept() -> None:
            server.accept()[0].close()
            accepted.append(True)

        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        socket.create_connection((host, server.getsockname()[1]), timeout=5).close()
        thread.join(timeout=5)
    assert accepted == [True]


def test_socketpair_is_allowed() -> None:
    # Windows builds socketpair from a loopback connection, which the guard must allow.
    left, right = socket.socketpair()
    with left, right:
        left.sendall(b"x")
        assert right.recv(1) == b"x"


@pytest.fixture(scope="module")
def lookup_error_in_module_fixture() -> type[BaseException] | None:
    try:
        socket.getaddrinfo("example.com", 443)
    except NetworkBlockedError as error:
        return type(error)
    return None


def test_guard_covers_fixtures_wider_than_one_test(
    lookup_error_in_module_fixture: type[BaseException] | None,
) -> None:
    assert lookup_error_in_module_fixture is NetworkBlockedError


def _look_up_with_a_function_imported_at_the_top() -> None:
    with pytest.raises(NetworkBlockedError):
        getaddrinfo("example.com", 443)


@pytest.mark.parametrize(
    "check",
    [
        test_connection_to_a_remote_address_is_blocked,
        test_connect_ex_to_a_remote_address_is_blocked,
        test_udp_send_to_a_remote_address_is_blocked,
        test_asyncio_connection_to_a_remote_address_is_blocked,
        _look_up_with_a_function_imported_at_the_top,
    ],
)
def test_a_spawned_worker_cannot_reach_a_remote_host(check: Callable[[], None]) -> None:
    # Unless the guard blocks it, the check raises in the child and the worker exits with 1.
    assert exit_code(start_worker(check)) == 0


def _fail() -> None:
    raise AssertionError("expected: the worker must report this failure")


def test_a_failure_in_a_spawned_worker_is_reported() -> None:
    assert exit_code(start_worker(_fail)) == 1


def _exit_early() -> None:
    sys.exit(0)


def test_a_spawned_worker_that_exits_early_is_reported_as_a_failure() -> None:
    assert exit_code(start_worker(_exit_early)) == 1


def _set(event: Event) -> None:
    event.set()


def test_a_spawned_worker_can_open_an_event_the_test_did_not_keep() -> None:
    assert exit_code(start_worker(_set, CONTEXT.Event())) == 0


def _return() -> None:
    pass


def _hang() -> None:
    threading.Event().wait(60)


def test_a_spawned_worker_that_does_not_end_is_killed() -> None:
    process = start_worker(_hang)
    with pytest.raises(TimeoutError):
        exit_code(process, timeout=0.1)
    assert process.exitcode is not None


def test_a_worker_whose_exit_code_is_never_read_is_killed_and_fails_the_test() -> None:
    process = start_worker(_hang)
    with pytest.raises(pytest.fail.Exception, match=process.name):
        fail_for_unchecked_workers()
    assert process.exitcode is not None


def test_a_closed_worker_whose_exit_code_is_never_read_fails_only_its_own_test() -> None:
    process = start_worker(_return)
    process.join(30)
    process.close()
    with pytest.raises(pytest.fail.Exception, match=process.name):
        fail_for_unchecked_workers()
    fail_for_unchecked_workers()


FORGETFUL_TEST = """\
from tests.worker import start_worker


def _return() -> None:
    pass


def test_forgets_its_worker() -> None:
    start_worker(_return)
"""


def test_every_test_is_checked_for_unread_workers(tmp_path: Path) -> None:
    run = run_inner_pytest(tmp_path, FORGETFUL_TEST)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "the test never read the exit code of" in run.stdout


def test_each_test_runs_in_its_own_directory(tmp_path: Path) -> None:
    assert Path.cwd() == tmp_path


def test_coverage_data_file_is_pinned_to_the_repo_root(pytestconfig: pytest.Config) -> None:
    data_file = Path(os.environ["COVERAGE_FILE"])
    assert data_file.is_absolute()
    assert data_file.parent == pytestconfig.rootpath


def test_an_existing_coverage_data_file_setting_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COVERAGE_FILE", "elsewhere/.coverage")
    pin_coverage_file(tmp_path)
    assert os.environ["COVERAGE_FILE"] == str(tmp_path / ".coverage")


def _reports(root: Path) -> tuple[Path, Path]:
    junit, data = root / ".pytest-results.xml", root / ".coverage"
    junit.write_text("", encoding="utf-8")
    data.write_text("", encoding="utf-8")
    return junit, data


def test_a_run_that_writes_no_reports_removes_the_old_ones(tmp_path: Path) -> None:
    junit, data = _reports(tmp_path)
    remove_unwritten_reports(tmp_path, None, coverage=False)
    assert not junit.exists()
    assert not data.exists()


def test_a_run_writing_its_junit_report_elsewhere_removes_the_old_one(tmp_path: Path) -> None:
    junit, data = _reports(tmp_path)
    remove_unwritten_reports(tmp_path, str(tmp_path / "other.xml"), coverage=True)
    assert not junit.exists()
    assert data.exists()


def test_a_run_that_rewrites_both_reports_keeps_them(tmp_path: Path) -> None:
    junit, data = _reports(tmp_path)
    remove_unwritten_reports(tmp_path, str(junit), coverage=True)
    assert junit.exists()
    assert data.exists()
