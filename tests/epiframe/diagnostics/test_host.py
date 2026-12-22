import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core import certificate, releases, system, wifi
from epiframe.core.network import CONNECTIVITY_TIMEOUT, CONNECTIVITY_URL
from epiframe.core.releases import Release
from epiframe.core.system import Throttled, Throttling, Usage
from epiframe.diagnostics import host
from epiframe.diagnostics.host import (
    CLOCK_HINT,
    DISK_HINT,
    HARDWARE_WATCHDOG_HINT,
    NETWORK_HINT,
    POWER_HINT,
    POWER_SAVE_HINT,
    SERVICE_HINT,
    SIGNAL_HINT,
    TEMPERATURE_HINT,
    UNCLEAN_HINT,
    UPDATE_HINT,
    USERS_HINT,
)
from epiframe.diagnostics.model import Finding, Level, error, ok, skipped, warning
from epiframe.plugins.problems import PluginState, ProblemStore
from epiframe.service import unclean
from epiframe.users.store import Users
from epiframe.version import VERSION

GIB = 1024**3

# --------------------------------------------------------------------- network


def test_internet(config: ConfigManager, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, float]] = []

    def check(url: str, timeout: float) -> None:
        calls.append((url, timeout))

    monkeypatch.setattr(host, "check_internet", check)

    assert host.internet(config) == ok("Connected")
    assert calls == [(CONNECTIVITY_URL, CONNECTIVITY_TIMEOUT)]


def test_no_internet(config: ConfigManager, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "check_internet", lambda url, timeout: "DNS failed")

    assert host.internet(config) == error("DNS failed", NETWORK_HINT)


@pytest.mark.parametrize(
    ("ages", "hint"),
    [
        ([], NETWORK_HINT),
        ([timedelta(seconds=59)], NETWORK_HINT),
        (
            [timedelta(seconds=10), timedelta(minutes=5, seconds=30)],
            host.DISPLAY_HINT.format(minutes=5, limit=8),
        ),
    ],
)
def test_no_internet_while_a_display_refresh_hangs(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    ages: list[timedelta],
    hint: str,
) -> None:
    patterns = []

    def running_for(pattern: str) -> list[timedelta]:
        patterns.append(pattern)
        return ages

    monkeypatch.setattr(host, "check_internet", lambda url, timeout: "SSL EOF")
    monkeypatch.setattr(system, "running_for", running_for)

    assert host.internet(config) == error("SSL EOF", hint)
    assert patterns == ["-m epiframe.display.process"]


class FakeWifi:
    """The Wi-Fi seen by the checks."""

    def __init__(self) -> None:
        self.state = wifi.LinkState.WORKS
        self.levels: dict[str, int] = {"wlan0": -55}
        self.saving: dict[str, bool | None] = {"wlan0": False}

    def interfaces(self) -> list[str]:
        return list(self.saving)

    def signal_level(self, name: str) -> int | None:
        return self.levels.get(name)

    def power_save(self, name: str) -> bool | None:
        return self.saving[name]


@pytest.fixture
def fake_wifi(monkeypatch: pytest.MonkeyPatch) -> FakeWifi:
    fake = FakeWifi()
    monkeypatch.setattr(wifi, "link_state", lambda: fake.state)
    for name in ("interfaces", "signal_level", "power_save"):
        monkeypatch.setattr(wifi, name, getattr(fake, name))
    return fake


@pytest.mark.parametrize(
    ("levels", "expected"),
    [
        ({"wlan0": -55}, ok("Connected, signal -55 dBm")),
        ({"wlan0": -70}, ok("Connected, signal -70 dBm")),
        ({"wlan0": -71}, warning("Connected, signal -71 dBm (weak)", SIGNAL_HINT)),
        ({"wlan0": -80}, warning("Connected, signal -80 dBm (weak)", SIGNAL_HINT)),
        ({"wlan0": -81}, error("Connected, signal -81 dBm (bad)", SIGNAL_HINT)),
        ({}, ok("Connected")),
    ],
)
def test_wifi_link(
    config: ConfigManager,
    fake_wifi: FakeWifi,
    levels: dict[str, int],
    expected: Finding,
) -> None:
    fake_wifi.levels = levels

    assert host.wifi_link(config) == expected


def test_wifi_signal_of_the_connected_interface(
    config: ConfigManager, fake_wifi: FakeWifi
) -> None:
    fake_wifi.saving = {"wlan0": False, "wlan1": False}
    fake_wifi.levels = {"wlan1": -60}

    assert host.wifi_link(config) == ok("Connected, signal -60 dBm")


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (wifi.LinkState.NONE, skipped("No Wi-Fi (or no NetworkManager)")),
        (
            wifi.LinkState.BROKEN,
            error("Not connected, or the router doesn't answer", NETWORK_HINT),
        ),
    ],
)
def test_wifi_link_not_working(
    config: ConfigManager,
    fake_wifi: FakeWifi,
    state: wifi.LinkState,
    expected: Finding,
) -> None:
    fake_wifi.state = state

    assert host.wifi_link(config) == expected


@pytest.mark.parametrize(
    ("saving", "expected"),
    [
        ({"wlan0": False}, ok("Off")),
        ({"wlan0": True, "wlan1": False}, warning("On (wlan0)", POWER_SAVE_HINT)),
        ({"wlan0": True, "wlan1": True}, warning("On (wlan0, wlan1)", POWER_SAVE_HINT)),
        ({"wlan0": None}, skipped("Can't be read (no iw)")),
        ({}, skipped("No Wi-Fi")),
    ],
)
def test_wifi_power_save(
    config: ConfigManager,
    fake_wifi: FakeWifi,
    saving: dict[str, bool | None],
    expected: Finding,
) -> None:
    fake_wifi.saving = saving

    assert host.wifi_power_save(config) == expected


# ---------------------------------------------------------------------- system


@pytest.mark.parametrize(
    ("free", "level"),
    [(2 * GIB, Level.OK), (GIB - 1, Level.WARNING), (100 * 1024**2 - 1, Level.ERROR)],
)
def test_disk_space(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    free: int,
    level: Level,
) -> None:
    folders: list[Path] = []

    def usage(path: Path) -> Usage:
        folders.append(path)
        return Usage(32 * GIB - free, 32 * GIB)

    monkeypatch.setattr(system, "disk_usage", usage)

    result = host.disk_space(config)

    assert result.level == level
    assert result.message.endswith(" GiB free of 32.0 GiB")
    assert result.hint == ("" if level == Level.OK else DISK_HINT)
    assert folders == [tmp_path]  # of photos.db


def test_disk_space_unknown(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(system, "disk_usage", lambda path: None)

    assert host.disk_space(config) == skipped(f"Can't be read for {tmp_path}")


@pytest.mark.parametrize(
    ("synchronized", "expected"),
    [
        (True, ok("Synchronised")),
        (False, warning("Not synchronised", CLOCK_HINT)),
        (None, skipped("Unknown (no timedatectl)")),
    ],
)
def test_clock(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    synchronized: bool | None,
    expected: Finding,
) -> None:
    monkeypatch.setattr(system, "clock_synchronized", lambda: synchronized)

    assert host.clock(config) == expected


NOTHING = Throttling(0)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (Throttled(NOTHING, NOTHING), ok("No under-voltage since the system start")),
        (
            Throttled(Throttling.UNDER_VOLTAGE, Throttling.UNDER_VOLTAGE),
            error("Under-voltage now", POWER_HINT),
        ),
        (
            Throttled(Throttling.SOFT_LIMIT, Throttling.UNDER_VOLTAGE),
            warning("Under-voltage since the system start", POWER_HINT),
        ),
        (
            Throttled(Throttling.THROTTLED, Throttling.THROTTLED),
            warning("The CPU is slowed down now (heat or power)", TEMPERATURE_HINT),
        ),
        (None, skipped("Unknown (not a Raspberry Pi, or no vcgencmd)")),
    ],
)
def test_power_supply(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    state: Throttled | None,
    expected: Finding,
) -> None:
    monkeypatch.setattr(system, "throttled", lambda: state)

    assert host.power_supply(config) == expected


@pytest.mark.parametrize(
    ("celsius", "units", "expected"),
    [
        (45.04, "metric", ok("45.0\N{DEGREE SIGN}C")),
        (45.0, "imperial", ok("113.0\N{DEGREE SIGN}F")),
        (70.0, "metric", warning("70.0\N{DEGREE SIGN}C", TEMPERATURE_HINT)),
        (80.0, "metric", error("80.0\N{DEGREE SIGN}C", TEMPERATURE_HINT)),
        (None, "metric", skipped("Unknown")),
    ],
)
def test_temperature(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    celsius: float | None,
    units: str,
    expected: Finding,
) -> None:
    config.set("units", units)
    monkeypatch.setattr(system, "temperature", lambda: celsius)

    assert host.temperature(config) == expected


@pytest.fixture
def systemd(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str | None], str]:
    """Properties of systemd and the units; a missing one: no systemd."""
    properties: dict[tuple[str, str | None], str] = {}
    monkeypatch.setattr(
        system,
        "systemd_property",
        lambda name, unit=None: properties.get((name, unit)),
    )
    return properties


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("15s", ok("On (15s)")),
        ("0", warning("Off", HARDWARE_WATCHDOG_HINT)),
        ("infinity", warning("Off", HARDWARE_WATCHDOG_HINT)),
        (None, skipped("Unknown (no systemd)")),
    ],
)
def test_hardware_watchdog(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    systemd: dict[tuple[str, str | None], str],
    value: str | None,
    expected: Finding,
) -> None:
    if value is not None:
        systemd["RuntimeWatchdogUSec", None] = value
    monkeypatch.setattr(system, "has_devices", lambda pattern: pattern == "watchdog")

    assert host.hardware_watchdog(config) == expected


def test_hardware_watchdog_without_device(
    config: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
    systemd: dict[tuple[str, str | None], str],
) -> None:
    systemd["RuntimeWatchdogUSec", None] = "0"
    monkeypatch.setattr(system, "has_devices", lambda pattern: False)

    assert host.hardware_watchdog(config) == skipped("No watchdog device")


# --------------------------------------------------------------------- service


SERVICE = system.SERVICE


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("active", ok("Running")),
        ("failed", warning("Not running (failed)", SERVICE_HINT)),
    ],
)
def test_service(
    config: ConfigManager,
    systemd: dict[tuple[str, str | None], str],
    state: str,
    expected: Finding,
) -> None:
    systemd["LoadState", SERVICE] = "loaded"
    systemd["ActiveState", SERVICE] = state

    assert host.service(config) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2min", ok("On (2min)")),
        ("0", warning("Off (an old service unit)", UPDATE_HINT)),
    ],
)
def test_service_watchdog(
    config: ConfigManager,
    systemd: dict[tuple[str, str | None], str],
    value: str,
    expected: Finding,
) -> None:
    systemd["LoadState", SERVICE] = "loaded"
    systemd["WatchdogUSec", SERVICE] = value

    assert host.service_watchdog(config) == expected


@pytest.mark.parametrize("load_state", ["not-found", None])
def test_service_not_installed(
    config: ConfigManager,
    systemd: dict[tuple[str, str | None], str],
    load_state: str | None,
) -> None:
    if load_state:
        systemd["LoadState", SERVICE] = load_state
    systemd["ActiveState", SERVICE] = "inactive"

    not_installed = skipped("Not installed as a system service")
    assert host.service(config) == not_installed
    assert host.service_watchdog(config) == not_installed


def test_version_not_checked(config: ConfigManager) -> None:
    config.set("check_new_version", "0")

    assert host.version(config) == skipped("Not checked (check_new_version is off)")


def test_version_newest(config: ConfigManager, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(releases, "fetch", lambda: [Release("v0.0.1", "url")])

    assert host.version(config) == ok(f"{VERSION} is the newest")


def test_version_available(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    newer = Release("v999.0.0", "https://example.com/v999.0.0")
    monkeypatch.setattr(releases, "fetch", lambda: [newer])

    assert host.version(config) == warning(
        f"v999.0.0 is available ({VERSION} installed)", releases.update_hint(newer)
    )


@pytest.mark.parametrize(
    "problem", [requests.ConnectionError("offline"), ValueError("Not a list")]
)
def test_version_unknown(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, problem: Exception
) -> None:
    def fetch() -> list[Release]:
        raise problem

    monkeypatch.setattr(releases, "fetch", fetch)

    assert host.version(config) == skipped(f"Can't check: {problem}")


def test_last_stop_clean(config: ConfigManager) -> None:
    assert host.last_stop(config) == ok("No unclean stop in the last 7 days")


def test_last_stop_unclean(config: ConfigManager) -> None:
    unclean.started(boot="a")
    unclean.started(boot="b")  # no clean stop before another boot

    result = host.last_stop(config)

    assert result.level == Level.WARNING
    assert result.message.startswith("Power cut or hang before ")
    assert result.hint == UNCLEAN_HINT


@pytest.fixture
def users_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "users.db"
    monkeypatch.setattr(paths, "USERS_DB_FILE", str(path))
    return path


def test_web_login_web_off(config: ConfigManager, users_file: Path) -> None:
    assert host.web_login(config) == skipped("The WebUI is off")


def test_web_login(config: ConfigManager, users_file: Path) -> None:
    config.set("use_web", "1")
    Users(users_file, "scrypt:1024:8:1").add("user", "secret")

    assert host.web_login(config) == ok("Login needed")


NO_USERS = warning(
    "No users: anybody in the network can use the WebUI and the API", USERS_HINT
)


def test_web_login_without_users(config: ConfigManager, users_file: Path) -> None:
    config.set("use_web", "1")
    Users(users_file)

    assert host.web_login(config) == NO_USERS


def test_web_login_without_users_file(config: ConfigManager, users_file: Path) -> None:
    config.set("use_web", "1")

    assert host.web_login(config) == NO_USERS
    assert not users_file.exists()  # the checks create nothing


def test_web_login_unreadable(config: ConfigManager, users_file: Path) -> None:
    config.set("use_web", "1")
    with closing(sqlite3.connect(users_file)) as db:
        db.execute("CREATE TABLE other (id INTEGER)")

    assert host.web_login(config) == skipped(f"Can't read {users_file}")


@dataclass(frozen=True)
class PluginRef:
    folder: str = "calendar"
    name: str = "Calendar"


def test_plugins_without_problems(config: ConfigManager) -> None:
    assert host.plugins(config) == ok("No problem reported")


def test_plugins_with_problems(config: ConfigManager) -> None:
    store = ProblemStore()
    store.report(PluginRef(), "No connection")
    store.report(PluginRef("spotify", "Spotify"), "Expired")

    result = host.plugins(config)

    assert result.level == Level.WARNING
    assert result.message.startswith("Calendar: No connection (since ")
    assert "; Spotify: Expired (since " in result.message
    assert result.hint == host.PLUGINS_HINT


@pytest.mark.parametrize(
    ("state", "text"),
    [
        (PluginState("C", "x"), "C: x"),
        (
            PluginState(
                "C",
                "x",
                datetime(2026, 12, 15, 10, 5),
                success=datetime(2026, 12, 14, 9, 0),
            ),
            "C: x (since 15.12 10:05, worked 14.12 09:00)",
        ),
    ],
)
def test_plugin_problem_text(state: PluginState, text: str) -> None:
    assert host.plugin_problem_text(state) == text


# ------------------------------------------------------------ WebUI certificate


@pytest.fixture
def https(config: ConfigManager) -> ConfigManager:
    config.set("use_web", "1")
    config.set("web_https", "1")
    return config


def test_web_certificate_https_off(config: ConfigManager) -> None:
    config.set("use_web", "1")

    assert host.web_certificate(config) == skipped("HTTPS is off")


def test_web_certificate_self_signed(https: ConfigManager) -> None:
    assert host.web_certificate(https) == skipped(
        "The service makes the self-signed certificate at its start"
    )
    files = certificate.self_signed()
    found = certificate.fingerprint(files.certificate)
    ends = certificate.valid_until(files.certificate)
    assert ends is not None

    assert host.web_certificate(https) == ok(
        f"Self-signed certificate until {ends:%Y-%m-%d}, SHA-256 {found}"
    )


def own_certificate(https: ConfigManager, tmp_path: Path, days: int) -> str:
    """An own certificate (a self-signed one moved) that ends in ``days`` days."""
    made = datetime.now(UTC) + timedelta(days=days - certificate.VALID_DAYS)
    files = certificate.self_signed(made)
    path = tmp_path / "own.pem"
    files.certificate.rename(path)
    https.set("web_certificate", str(path))
    ends = certificate.valid_until(path)
    assert ends is not None
    return f"{ends:%Y-%m-%d}"


def test_web_certificate_own(https: ConfigManager, tmp_path: Path) -> None:
    ends = own_certificate(https, tmp_path, 90)

    finding = host.web_certificate(https)

    assert finding.level == Level.OK
    assert finding.message.startswith(f"Own certificate until {ends}, SHA-256 ")


def test_web_certificate_ends_soon(https: ConfigManager, tmp_path: Path) -> None:
    own_certificate(https, tmp_path, 10)

    finding = host.web_certificate(https)

    assert finding.level == Level.WARNING
    assert finding.hint == host.CERTIFICATE_HINT


@pytest.mark.parametrize("own", [True, False])
def test_web_certificate_ended(https: ConfigManager, tmp_path: Path, own: bool) -> None:
    ends = own_certificate(https, tmp_path, -1)
    if not own:
        (tmp_path / "own.pem").rename(paths.WEB_CERTIFICATE_FILE)
        https.set("web_certificate", "")

    kind = "Own certificate" if own else "Self-signed certificate"
    hint = host.CERTIFICATE_HINT if own else host.SELF_SIGNED_HINT
    assert host.web_certificate(https) == error(f"{kind} ended on {ends}", hint)


def test_web_certificate_unreadable(https: ConfigManager, tmp_path: Path) -> None:
    https.set("web_certificate", str(tmp_path / "none.pem"))

    assert host.web_certificate(https) == error(
        f"Can't read the certificate {tmp_path / 'none.pem'}", host.CERTIFICATE_HINT
    )
