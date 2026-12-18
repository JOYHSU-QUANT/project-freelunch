"""The guards in tests/conftest.py that every test relies on."""

import os
import socket
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import NetworkBlockedError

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
    ],
    ids=["getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"],
)
def test_remote_name_lookup_is_blocked(lookup: Callable[[], object]) -> None:
    with pytest.raises(NetworkBlockedError):
        lookup()


def test_loopback_name_lookup_is_allowed() -> None:
    assert socket.gethostbyname("localhost").startswith("127.")


def test_udp_send_to_a_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.sendto(b"x", (UNROUTABLE, 53))


# Windows has no sendmsg. In CI a missing sendmsg must fail this test, not skip it.
@pytest.mark.skipif(
    not hasattr(socket.socket, SENDMSG) and not os.environ.get("CI"),
    reason="this platform has no socket.sendmsg",
)
def test_udp_sendmsg_to_a_remote_address_is_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NetworkBlockedError):
            # By name: the Windows type stubs have no sendmsg.
            getattr(sock, SENDMSG)([b"x"], [], 0, (UNROUTABLE, 53))


def test_udp_send_to_loopback_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            assert sender.sendto(b"x", receiver.getsockname()) == 1


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_connections_are_allowed(host: str) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        accepted = threading.Thread(target=lambda: server.accept()[0].close())
        accepted.start()
        socket.create_connection((host, port), timeout=5).close()
        accepted.join(timeout=5)


def test_socketpair_is_allowed() -> None:
    left, right = socket.socketpair()
    left.close()
    right.close()


def test_each_test_runs_in_its_own_directory(tmp_path: Path) -> None:
    assert Path.cwd() == tmp_path
