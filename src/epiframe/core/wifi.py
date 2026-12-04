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

from epiframe.core.system import COMMAND_TIMEOUT, privileged, run

NMCLI = "nmcli"
PING = "ping"
ROUTE_FILE = Path("/proc/net/route")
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


def _output(command: list[str]) -> str | None:
    """The output of ``command``, ``None`` if it can't run or fails."""
    try:
        result = subprocess.run(  # noqa: S603 - argument list, no shell
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def wifi_connected() -> bool | None:
    """Whether a Wi-Fi device is connected; ``None`` without NetworkManager or
    without a Wi-Fi device."""
    states = _wifi_states(_output([NMCLI, "-t", "-f", "TYPE,STATE", "device"]))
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
