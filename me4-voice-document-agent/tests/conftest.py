"""Offline suite egress guard: a connection to any non-loopback address fails the run.

Python-level connects (sockets, asyncio, aiohttp, httpx) in the test process are checked. Unix sockets and
loopback are allowed. Child processes are covered separately by running the suite in a loopback-only network
namespace when qualifying a release.
"""

import ipaddress
import socket

BLOCKED = []
_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex


def loopback(address):
    if not isinstance(address, tuple):
        return True  # AF_UNIX path
    host = str(address[0]).split("%")[0]
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return ip.is_loopback or bool(mapped and mapped.is_loopback)


def checked(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not loopback(address):
        BLOCKED.append(repr(address))
        raise ConnectionRefusedError(f"offline test suite: blocked connection to {address!r}")


def connect(self, address):
    checked(self, address)
    return _connect(self, address)


def connect_ex(self, address):
    checked(self, address)
    return _connect_ex(self, address)


socket.socket.connect, socket.socket.connect_ex = connect, connect_ex


def pytest_sessionfinish(session, exitstatus):
    if BLOCKED:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"egress guard: {len(BLOCKED)} non-loopback connection(s) blocked"
                                + (f": {sorted(set(BLOCKED))}" if BLOCKED else ""))
