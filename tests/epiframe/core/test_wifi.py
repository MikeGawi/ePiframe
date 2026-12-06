import subprocess
from pathlib import Path
from typing import Any

import pytest

from epiframe.core import wifi
from epiframe.core.wifi import (
    PING_TIMEOUT,
    RADIO_PAUSE,
    WIFI_OFF,
    WIFI_ON,
    LinkState,
    answers,
    default_gateway,
    link_state,
    restart_wifi,
    wifi_connected,
)

HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\n"
# 192.168.1.1 as the kernel writes it on a little-endian machine
DEFAULT = "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\n"
LOCAL = "wlan0\t0001A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\n"


def completed(code: int = 0, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, "")


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The commands run (by default they succeed with no output)."""
    calls: list[list[str]] = []

    def fake(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return completed()

    monkeypatch.setattr(subprocess, "run", fake)
    return calls


def answer(
    monkeypatch: pytest.MonkeyPatch,
    result: subprocess.CompletedProcess[str] | Exception,
) -> None:
    def fake(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(subprocess, "run", fake)


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("loopback:connected (externally)\nwifi:connected\n", True),
        ("wifi:disconnected\nwifi-p2p:disconnected\n", False),
        ("wifi:connecting (getting IP configuration)\n", False),
        ("ethernet:connected\nloopback:connected (externally)\n", None),
        ("", None),
    ],
)
def test_wifi_connected(
    monkeypatch: pytest.MonkeyPatch, stdout: str, expected: bool | None
) -> None:
    answer(monkeypatch, completed(stdout=stdout))

    assert wifi_connected() is expected


@pytest.mark.parametrize(
    "result",
    [
        completed(8, "wifi:connected\n"),  # NetworkManager not running
        FileNotFoundError("nmcli"),
        subprocess.TimeoutExpired("nmcli", 30),
    ],
)
def test_wifi_connected_without_networkmanager(
    monkeypatch: pytest.MonkeyPatch,
    result: subprocess.CompletedProcess[str] | Exception,
) -> None:
    answer(monkeypatch, result)

    assert wifi_connected() is None


def test_wifi_connected_command(commands: list[list[str]]) -> None:
    wifi_connected()

    assert commands == [["nmcli", "-t", "-f", "TYPE,STATE", "device"]]


@pytest.mark.parametrize(
    ("routes", "expected"),
    [
        (HEADER + LOCAL + DEFAULT, "192.168.1.1"),
        (HEADER + LOCAL, None),
        # a default route without a gateway (point-to-point)
        (HEADER + "ppp0\t00000000\t00000000\t0001\t0\t0\t0\t00000000\n", None),
        (
            HEADER + "broken line\n" + "wlan0\t00000000\tXYZ\t0003\n" + DEFAULT,
            "192.168.1.1",
        ),
        ("", None),
    ],
)
def test_default_gateway(tmp_path: Path, routes: str, expected: str | None) -> None:
    route_file = tmp_path / "route"
    route_file.write_text(routes)

    assert default_gateway(route_file) == expected


def test_default_gateway_without_the_file(tmp_path: Path) -> None:
    assert default_gateway(tmp_path / "missing") is None


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (completed(0), True),
        (completed(1), False),
        (completed(2), None),  # e.g. not permitted
        (FileNotFoundError("ping"), None),
        (subprocess.TimeoutExpired("ping", 30), None),
    ],
)
def test_answers(
    monkeypatch: pytest.MonkeyPatch,
    result: subprocess.CompletedProcess[str] | Exception,
    expected: bool | None,
) -> None:
    answer(monkeypatch, result)

    assert answers("192.168.1.1") is expected


def test_answers_command(commands: list[list[str]]) -> None:
    answers("192.168.1.1")

    assert commands == [
        ["ping", "-c", "1", "-n", "-W", str(PING_TIMEOUT), "192.168.1.1"]
    ]


@pytest.mark.parametrize(
    ("connected", "gateway", "ping", "expected"),
    [
        (None, None, None, LinkState.NONE),
        (False, None, None, LinkState.BROKEN),
        (True, None, None, LinkState.BROKEN),  # no default route
        (True, "192.168.1.1", False, LinkState.BROKEN),  # a hung Wi-Fi chip
        (True, "192.168.1.1", True, LinkState.WORKS),
        (True, "192.168.1.1", None, LinkState.WORKS),  # no ping: NetworkManager
    ],
)
def test_link_state(
    monkeypatch: pytest.MonkeyPatch,
    connected: bool | None,
    gateway: str | None,
    ping: bool | None,
    expected: LinkState,
) -> None:
    pinged: list[str] = []

    def fake_answers(host: str) -> bool | None:
        pinged.append(host)
        return ping

    monkeypatch.setattr(wifi, "wifi_connected", lambda: connected)
    monkeypatch.setattr(wifi, "default_gateway", lambda: gateway)
    monkeypatch.setattr(wifi, "answers", fake_answers)

    assert link_state() is expected
    assert pinged == ([gateway] if gateway else [])


@pytest.fixture
def normal_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("os.geteuid", lambda: 1000)


@pytest.mark.usefixtures("normal_user")
def test_restart_wifi(commands: list[list[str]]) -> None:
    pauses: list[float] = []

    assert restart_wifi(pauses.append) is True

    assert commands == [["sudo", "-n", *WIFI_OFF], ["sudo", "-n", *WIFI_ON]]
    assert pauses == [RADIO_PAUSE]


@pytest.mark.usefixtures("normal_user")
def test_restart_wifi_stops_when_off_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    answer(monkeypatch, completed(1))
    pauses: list[float] = []

    assert restart_wifi(pauses.append) is False

    assert pauses == []


@pytest.mark.usefixtures("normal_user")
def test_restart_wifi_reports_a_failed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    results = [completed(0), completed(1)]
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: results.pop(0))

    assert restart_wifi(lambda seconds: None) is False
    assert results == []


WIRELESS = """\
Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
wlan1: 0000    0.    0.  -256        0      0      0      0      0        0
wlan0: 0000   45.  -65.  -256        0      0      0      0      0        0
broken: 0000
"""


def test_interfaces(tmp_path: Path) -> None:
    for name in ("wlan1", "wlan0"):
        (tmp_path / name / "wireless").mkdir(parents=True)
    (tmp_path / "eth0").mkdir()

    assert wifi.interfaces(tmp_path) == ["wlan0", "wlan1"]


@pytest.mark.parametrize(
    ("interface", "level"),
    [("wlan0", -65), ("wlan1", None), ("broken", None), ("wlan9", None)],
)
def test_signal_level(tmp_path: Path, interface: str, level: int | None) -> None:
    path = tmp_path / "wireless"
    path.write_text(WIRELESS)

    assert wifi.signal_level(interface, path) == level


def test_signal_level_without_file(tmp_path: Path) -> None:
    assert wifi.signal_level("wlan0", tmp_path / "missing") is None


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [("Power save: on\n", True), ("Power save: off\n", False), ("other\n", None)],
)
def test_power_save(
    monkeypatch: pytest.MonkeyPatch,
    commands: list[list[str]],
    stdout: str,
    expected: bool | None,
) -> None:
    monkeypatch.setattr(wifi, "tool", lambda name: f"/usr/sbin/{name}")
    answer(monkeypatch, completed(stdout=stdout))

    assert wifi.power_save("wlan0") is expected


def test_power_save_command(
    monkeypatch: pytest.MonkeyPatch, commands: list[list[str]]
) -> None:
    monkeypatch.setattr(wifi, "tool", lambda name: f"/usr/sbin/{name}")

    wifi.power_save("wlan0")

    assert commands == [["/usr/sbin/iw", "dev", "wlan0", "get", "power_save"]]


def test_power_save_without_iw(
    monkeypatch: pytest.MonkeyPatch, commands: list[list[str]]
) -> None:
    monkeypatch.setattr(wifi, "tool", lambda name: None)

    assert wifi.power_save("wlan0") is None
    assert commands == []
