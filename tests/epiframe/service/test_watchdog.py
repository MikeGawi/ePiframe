import logging
import os
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from epiframe.service.watchdog import (
    ALIVE,
    HEALTHY_AGAIN,
    UNHEALTHY,
    Watchdog,
    notify,
    watchdog_interval,
)


@pytest.fixture
def listener(tmp_path: Path) -> Iterator[tuple[socket.socket, str]]:
    """A datagram socket like systemd's notification socket."""
    path = tmp_path / "notify"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(path))
        server.settimeout(5)
        yield server, str(path)


def test_notify(listener: tuple[socket.socket, str]) -> None:
    server, path = listener

    assert notify("READY=1", {"NOTIFY_SOCKET": path})

    assert server.recv(100) == b"READY=1"


def test_notify_abstract_socket() -> None:
    name = f"epiframe-test-{os.getpid()}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind("\0" + name)
        server.settimeout(5)

        assert notify("WATCHDOG=1", {"NOTIFY_SOCKET": "@" + name})

        assert server.recv(100) == b"WATCHDOG=1"


def test_notify_without_systemd() -> None:
    assert not notify("READY=1", {})
    assert not notify("READY=1", {"NOTIFY_SOCKET": ""})


def test_notify_error_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert not notify("READY=1", {"NOTIFY_SOCKET": str(tmp_path / "missing")})

    assert (
        caplog.records[-1]
        .getMessage()
        .startswith("Error notifying systemd (READY=1): ")
    )


@pytest.mark.parametrize(
    ("environ", "interval"),
    [
        ({"WATCHDOG_USEC": "120000000"}, 60.0),
        ({"WATCHDOG_USEC": "120000000", "WATCHDOG_PID": "42"}, 60.0),
        ({"WATCHDOG_USEC": "120000000", "WATCHDOG_PID": "43"}, None),  # another one
        ({"WATCHDOG_USEC": "0"}, None),
        ({"WATCHDOG_USEC": "many"}, None),
        ({}, None),
    ],
)
def test_watchdog_interval(environ: dict[str, str], interval: float | None) -> None:
    assert watchdog_interval(environ, pid=42) == interval


def test_watchdog_interval_of_this_process() -> None:
    environ = {"WATCHDOG_USEC": "2000000", "WATCHDOG_PID": str(os.getpid())}

    assert watchdog_interval(environ) == 1.0


def recorder(sent: list[str]) -> Callable[[str], bool]:
    def send(message: str) -> bool:
        sent.append(message)
        return True

    return send


class Health:
    def __init__(self, *answers: str | Exception | None) -> None:
        self.answers = list(answers)

    def __call__(self) -> str | None:
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_check_notifies_only_while_healthy(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    sent: list[str] = []
    health = Health(None, "the web thread stopped", "the web thread stopped", None)
    watchdog = Watchdog(1, health, threading.Event(), recorder(sent))

    for _ in range(4):
        watchdog.check()

    assert sent == [ALIVE, ALIVE]
    # each change is logged once
    assert [record.getMessage() for record in caplog.records] == [
        UNHEALTHY.format("the web thread stopped"),
        HEALTHY_AGAIN,
    ]


def test_broken_health_check_counts_as_unhealthy(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sent: list[str] = []
    watchdog = Watchdog(1, Health(OSError("no")), threading.Event(), recorder(sent))

    watchdog.check()

    assert sent == []
    assert watchdog.problem == "error checking the health: no"
    assert caplog.records[-1].getMessage() == UNHEALTHY.format(watchdog.problem)


def test_run_until_stopped() -> None:
    stopping = threading.Event()
    sent: list[str] = []

    def send(message: str) -> bool:
        sent.append(message)
        if len(sent) == 3:
            stopping.set()
        return True

    Watchdog(0.01, lambda: None, stopping, send).run()

    assert sent == [ALIVE] * 3
