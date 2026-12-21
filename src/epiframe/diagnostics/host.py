"""Checks of the computer the frame runs on: network, system and the service."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core import releases, system, wifi
from epiframe.core.network import CONNECTIVITY_TIMEOUT, CONNECTIVITY_URL, check_internet
from epiframe.diagnostics.model import Finding, error, ok, skipped, warning
from epiframe.display import process as display_process
from epiframe.plugins.problems import PluginState, ProblemStore
from epiframe.service import unclean
from epiframe.version import VERSION

GIBIBYTE = 1024**3
DISK_LOW = GIBIBYTE  # free bytes: a warning below
DISK_FULL = 100 * 1024**2  # an error below: the databases and photos can't be written
TEMPERATURE_HIGH = 70.0  # degrees Celsius: a warning from
TEMPERATURE_CRITICAL = 80.0  # an error from: the Raspberry Pi slows down
SIGNAL_WEAK = -70  # dBm: a warning below
SIGNAL_BAD = -80  # an error below
OFF_VALUES = ("", "0", "infinity")  # systemd watchdog times that mean off
NOT_FOUND = "not-found"  # LoadState of a unit that isn't installed

NETWORK_HINT = (
    "Check the router and the Wi-Fi; the frame restarts its Wi-Fi itself after"
    " a while offline (network_recovery)."
)
# a display refresh running longer probably hangs (it takes a minute at most)
DISPLAY_BUSY = timedelta(minutes=1)
DISPLAY_HINT = (
    "A display refresh has been running for {minutes} min: a display driver"
    " waiting for a panel that doesn't answer can take all the CPU of a"
    " Raspberry Pi Zero, so the connections time out. The service stops it after"
    " {limit} min at most and tries again; check the display cable and the"
    " power supply if it happens often."
)
SIGNAL_HINT = "Move the frame or the router, or add a Wi-Fi repeater."
POWER_SAVE_HINT = (
    "It drops the Wi-Fi of a Raspberry Pi: see INSTALL.md 'Wi-Fi power saving'"
    " (the installer turns it off)."
)
DISK_HINT = "Free some space: old logs, backups, photos."
CLOCK_HINT = (
    "The schedule and Google Drive need the right time: check the network and"
    " timedatectl status."
)
POWER_HINT = (
    "Use a good 5 V power supply (the official one) and a short USB cable: low"
    " voltage causes SD card errors, Wi-Fi drops and display failures."
)
TEMPERATURE_HINT = "Give the Raspberry Pi more air (a case with holes, a heat sink)."
HARDWARE_WATCHDOG_HINT = (
    "It reboots a hung system: see INSTALL.md 'Hardware watchdog' (the"
    " installer turns it on)."
)
UPDATE_HINT = (
    "Update ePiframe (sudo ./install.sh --update, or the DEB package again):"
    " it installs the current service unit."
)
SERVICE_HINT = (
    "Start it: sudo systemctl start ePiframe (see INSTALL.md 'Service control')."
)
UNCLEAN_HINT = (
    "Power the frame off from the WebUI Tools page before unplugging it; check"
    " the power supply. See INSTALL.md 'Unclean stops'."
)
USERS_HINT = "Add a user: epiframe users (see INSTALL.md 'WebUI Users')."


# --------------------------------------------------------------------- network


def internet(config: ConfigManager) -> Finding:
    problem = check_internet(CONNECTIVITY_URL, CONNECTIVITY_TIMEOUT)
    return ok("Connected") if problem is None else error(problem, network_hint())


def network_hint() -> str:
    """How to fix a failed connection: a display refresh that hangs first."""
    ages = system.running_for(f"-m {display_process.MODULE}")
    busy = max(ages, default=timedelta())
    if busy < DISPLAY_BUSY:
        return NETWORK_HINT
    return DISPLAY_HINT.format(
        minutes=int(busy.total_seconds() // 60),
        limit=int(display_process.TIMEOUT // 60),
    )


def wifi_link(config: ConfigManager) -> Finding:
    state = wifi.link_state()
    if state == wifi.LinkState.NONE:
        return skipped("No Wi-Fi (or no NetworkManager)")
    if state == wifi.LinkState.BROKEN:
        return error("Not connected, or the router doesn't answer", NETWORK_HINT)
    levels = filter(None, map(wifi.signal_level, wifi.interfaces()))
    return _signal(next(levels, None))


def _signal(level: int | None) -> Finding:
    if level is None:
        return ok("Connected")
    text = f"Connected, signal {level} dBm"
    if level < SIGNAL_BAD:
        return error(f"{text} (bad)", SIGNAL_HINT)
    if level < SIGNAL_WEAK:
        return warning(f"{text} (weak)", SIGNAL_HINT)
    return ok(text)


def wifi_power_save(config: ConfigManager) -> Finding:
    states = {name: wifi.power_save(name) for name in wifi.interfaces()}
    if not states:
        return skipped("No Wi-Fi")
    on = _power_saving(states)
    if on:
        return warning(f"On ({', '.join(on)})", POWER_SAVE_HINT)
    if False in states.values():
        return ok("Off")
    return skipped("Can't be read (no iw)")


def _power_saving(states: dict[str, bool | None]) -> list[str]:
    return [name for name, state in states.items() if state]


# ---------------------------------------------------------------------- system


def disk_space(config: ConfigManager) -> Finding:
    folder = Path(config.get("photo_db_file")).absolute().parent
    usage = system.disk_usage(folder)
    if usage is None:
        return skipped(f"Can't be read for {folder}")
    free = usage.total - usage.used
    text = f"{free / GIBIBYTE:.1f} GiB free of {usage.total / GIBIBYTE:.1f} GiB"
    if free < DISK_FULL:
        return error(text, DISK_HINT)
    if free < DISK_LOW:
        return warning(text, DISK_HINT)
    return ok(text)


def clock(config: ConfigManager) -> Finding:
    synchronized = system.clock_synchronized()
    if synchronized is None:
        return skipped("Unknown (no timedatectl)")
    if synchronized:
        return ok("Synchronised")
    return warning("Not synchronised", CLOCK_HINT)


def power_supply(config: ConfigManager) -> Finding:
    state = system.throttled()
    if state is None:
        return skipped("Unknown (not a Raspberry Pi, or no vcgencmd)")
    voltage = system.Throttling.UNDER_VOLTAGE
    if voltage in state.now:
        return error("Under-voltage now", POWER_HINT)
    if voltage in state.since_boot:
        return warning("Under-voltage since the system start", POWER_HINT)
    if state.now:
        return warning("The CPU is slowed down now (heat or power)", TEMPERATURE_HINT)
    return ok("No under-voltage since the system start")


def temperature(config: ConfigManager) -> Finding:
    celsius = system.temperature()
    if celsius is None:
        return skipped("Unknown")
    text = system.degrees(celsius, metric=config.get("units") == "metric")
    if celsius >= TEMPERATURE_CRITICAL:
        return error(text, TEMPERATURE_HINT)
    if celsius >= TEMPERATURE_HIGH:
        return warning(text, TEMPERATURE_HINT)
    return ok(text)


def hardware_watchdog(config: ConfigManager) -> Finding:
    value = system.systemd_property("RuntimeWatchdogUSec")
    if value is None:
        return skipped("Unknown (no systemd)")
    if value not in OFF_VALUES:
        return ok(f"On ({value})")
    if not system.has_devices("watchdog"):
        return skipped("No watchdog device")
    return warning("Off", HARDWARE_WATCHDOG_HINT)


# --------------------------------------------------------------------- service


def _service(name: str) -> str | None:
    """A property of the ePiframe service, ``None`` if it isn't installed."""
    if system.systemd_property("LoadState", system.SERVICE) in (None, NOT_FOUND):
        return None
    return system.systemd_property(name, system.SERVICE)


def service(config: ConfigManager) -> Finding:
    state = _service("ActiveState")
    if state is None:
        return skipped("Not installed as a system service")
    if state == "active":
        return ok("Running")
    return warning(f"Not running ({state})", SERVICE_HINT)


def service_watchdog(config: ConfigManager) -> Finding:
    value = _service("WatchdogUSec")
    if value is None:
        return skipped("Not installed as a system service")
    if value in OFF_VALUES:
        return warning("Off (an old service unit)", UPDATE_HINT)
    return ok(f"On ({value})")


def version(config: ConfigManager) -> Finding:
    if not config.getint("check_new_version"):
        return skipped("Not checked (check_new_version is off)")
    try:
        release = releases.newest(releases.fetch())
    except (requests.RequestException, ValueError) as exception:
        return skipped(f"Can't check: {exception}")
    if release is None:
        return ok(f"{VERSION} is the newest")
    return warning(
        f"{release.tag} is available ({VERSION} installed)",
        releases.update_hint(release),
    )


def last_stop(config: ConfigManager) -> Finding:
    last = unclean.last_unclean()
    if last is None:
        return ok("No unclean stop in the last 7 days")
    return warning(last.text(), UNCLEAN_HINT)


def has_users(path: Path) -> bool | None:
    """Whether the users database has a user (read only); ``None`` if it can't
    be read."""
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return None


def web_login(config: ConfigManager) -> Finding:
    if not config.getint("use_web"):
        return skipped("The WebUI is off")
    users = has_users(Path(paths.USERS_DB_FILE).absolute())
    if users is None:
        return skipped(f"Can't read {paths.USERS_DB_FILE}")
    if users:
        return ok("Login needed")
    return warning(
        "No users: anybody in the network can use the WebUI and the API",
        USERS_HINT,
    )


CERTIFICATE_HINT = (
    "Renew it (e.g. certbot renew), make it readable by the user of the service"
    " and restart the service; see HTTPS in INSTALL.md."
)
SELF_SIGNED_HINT = "Restart the service: it makes a new one."
CERTIFICATE_WARNING_DAYS = 30


def web_certificate(config: ConfigManager) -> Finding:
    """The certificate of the HTTPS WebUI, with its fingerprint to compare with
    the one the browser shows."""
    if not _https(config):
        return skipped("HTTPS is off")
    own = config.get("web_certificate")
    path = Path(own or paths.WEB_CERTIFICATE_FILE)
    found = _certificate(path)
    if found is not None:
        return _certificate_finding(bool(own), *found)
    if own:
        return error(f"Can't read the certificate {path}", CERTIFICATE_HINT)
    return skipped("The service makes the self-signed certificate at its start")


def _https(config: ConfigManager) -> bool:
    return bool(config.getint("use_web") and config.getint("web_https"))


def _certificate(path: Path) -> tuple[datetime, str] | None:
    """When the certificate ends and its fingerprint."""
    from epiframe.core import certificate  # noqa: PLC0415 - only for HTTPS

    ends, found = certificate.valid_until(path), certificate.fingerprint(path)
    return None if ends is None or found is None else (ends, found)


CERTIFICATE_KINDS = {
    True: ("Own certificate", CERTIFICATE_HINT),
    False: ("Self-signed certificate", SELF_SIGNED_HINT),
}


def _certificate_finding(own: bool, ends: datetime, found: str) -> Finding:
    left = ends - datetime.now(UTC)
    kind, hint = CERTIFICATE_KINDS[own]
    if left <= timedelta(0):
        return error(f"{kind} ended on {ends:%Y-%m-%d}", hint)
    text = f"{kind} until {ends:%Y-%m-%d}, SHA-256 {found}"
    if own and left < timedelta(days=CERTIFICATE_WARNING_DAYS):
        return warning(text, hint)
    return ok(text)


PLUGINS_HINT = (
    "See the settings of the plugin and the log (Log page); the plugin may say"
    " what to do in the problem itself."
)
WHEN = "%d.%m %H:%M"


def plugin_problem_text(state: PluginState) -> str:
    """``Calendar: no connection (since 14.12 10:05, worked 14.12 09:00)``."""
    times = [f"since {state.since.strftime(WHEN)}"] if state.since else []
    if state.success:
        times.append(f"worked {state.success.strftime(WHEN)}")
    when = f" ({', '.join(times)})" if times else ""
    return f"{state.name}: {state.problem}{when}"


def plugins(config: ConfigManager) -> Finding:
    """The problems the plugins reported (the service, the photo update)."""
    problems = ProblemStore().problems().values()
    if not problems:
        return ok("No problem reported")
    return warning("; ".join(map(plugin_problem_text, problems)), PLUGINS_HINT)
