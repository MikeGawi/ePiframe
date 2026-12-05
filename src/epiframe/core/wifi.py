"""The Wi-Fi of the frame: whether its local network works, and its restart.

NetworkManager (``nmcli``, Raspberry Pi OS since Bookworm) tells whether a Wi-Fi
device is connected; the default gateway (the router, from ``/proc/net/route``)
answering a ping tells whether the connection really carries data: a Wi-Fi chip
that hangs may stay "connected". A frame without NetworkManager or without a
Wi-Fi device (e.g. on Ethernet) has nothing to check or restart here.

The restart turns the Wi-Fi radio off and on (``nmcli radio wifi``): the
interface goes down, comes up and NetworkManager connects it again. It needs
root: the service runs it through ``sudo -n``, allowed by the sudoers rule of the
installer (``/etc/sudoers.d/epiframe``).
"""

import enum
import ipaddress
import subprocess
from collections.abc import Callable
from pathlib import Path

from epiframe.core.system import COMMAND_TIMEOUT, output, privileged, run, tool

NMCLI = "nmcli"
PING = "ping"
IW = "iw"
ROUTE_FILE = Path("/proc/net/route")
NET_DIR = Path("/sys/class/net")
WIRELESS_FILE = Path("/proc/net/wireless")
POWER_SAVE = {"Power save: on": True, "Power save: off": False}
PING_TIMEOUT = 3  # seconds
RADIO_PAUSE = 5  # seconds between turning the radio off and on
RTF_GATEWAY = 0x2  # route flag: through a gateway
PING_RESULTS = {0: True, 1: False}  # exit codes of ping: answered, no answer
WIFI_OFF = [NMCLI, "radio", "wifi", "off"]
WIFI_ON = [NMCLI, "radio", "wifi", "on"]


class LinkState(enum.Enum):
    """The local network of the frame."""

    NONE = "none"  # no NetworkManager or no Wi-Fi device: nothing to check
    WORKS = "works"  # Wi-Fi connected and the gateway answers
    BROKEN = "broken"  # Wi-Fi not connected, no gateway or it doesn't answer


def wifi_connected() -> bool | None:
    """Whether a Wi-Fi device is connected; ``None`` without NetworkManager or
    without a Wi-Fi device."""
    states = _wifi_states(output([NMCLI, "-t", "-f", "TYPE,STATE", "device"]))
    return "connected" in states if states else None


def _wifi_states(text: str | None) -> list[str]:
    """The states of the Wi-Fi devices in ``nmcli -t -f TYPE,STATE device``."""
    fields = (line.partition(":") for line in (text or "").splitlines())
    return [state for kind, _, state in fields if kind == "wifi"]


def default_gateway(route_file: Path = ROUTE_FILE) -> str | None:
    """The IPv4 address of the default gateway, ``None`` without one."""
    try:
        lines = route_file.read_text().splitlines()[1:]
    except OSError:
        return None
    return next(filter(None, map(_gateway, lines)), None)


def _gateway(route: str) -> str | None:
    """The gateway of a default route line of ``/proc/net/route``."""
    fields = route.split()
    try:
        destination, address, flags = fields[1], int(fields[2], 16), int(fields[3], 16)
    except (IndexError, ValueError):
        return None
    if destination != "00000000" or not flags & RTF_GATEWAY:
        return None
    # the kernel writes the address in the byte order of the machine
    return str(ipaddress.IPv4Address(address.to_bytes(4, "little")))


def answers(host: str) -> bool | None:
    """Whether ``host`` answers a ping; ``None`` if ping can't run or fails
    for another reason than no answer (exit code 1), e.g. not permitted."""
    command = [PING, "-c", "1", "-n", "-W", str(PING_TIMEOUT), host]
    try:
        result = subprocess.run(  # noqa: S603 - argument list, no shell
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return PING_RESULTS.get(result.returncode)


def link_state() -> LinkState:
    """Whether the Wi-Fi connection of the frame works (a ping that can't run
    leaves it to NetworkManager)."""
    connected = wifi_connected()
    if connected is None:
        return LinkState.NONE
    gateway = default_gateway() if connected else None
    if gateway is None or answers(gateway) is False:
        return LinkState.BROKEN
    return LinkState.WORKS


def restart_wifi(pause: Callable[[float], object]) -> bool:
    """Turn the Wi-Fi radio off and on (``pause`` waits between them); return
    whether both commands succeeded (failures are logged)."""
    if not run(privileged(WIFI_OFF)):
        return False
    pause(RADIO_PAUSE)
    return run(privileged(WIFI_ON))


def interfaces(net_dir: Path = NET_DIR) -> list[str]:
    """The names of the Wi-Fi interfaces, e.g. ``["wlan0"]``."""
    return sorted(path.parent.name for path in net_dir.glob("*/wireless"))


def signal_level(interface: str, wireless_file: Path = WIRELESS_FILE) -> int | None:
    """The signal level of ``interface`` in dBm (e.g. ``-60``), ``None`` if the
    kernel doesn't report it."""
    try:
        lines = wireless_file.read_text().splitlines()[2:]  # two header lines
    except OSError:
        return None
    for line in lines:
        name, _, values = line.partition(":")
        if name.strip() == interface:
            return _level(values.split())
    return None


def _level(fields: list[str]) -> int | None:
    """The level of the fields ``status link level noise ...`` (``-65.``)."""
    try:
        level = int(float(fields[2]))
    except (IndexError, ValueError):
        return None
    return level if level < 0 else None  # 0: not measured


def power_save(interface: str) -> bool | None:
    """Whether Wi-Fi power saving is on for ``interface``; ``None`` if it can't
    be read (no ``iw``)."""
    path = tool(IW)
    text = output([path, "dev", interface, "get", "power_save"]) if path else None
    return POWER_SAVE.get((text or "").strip())
