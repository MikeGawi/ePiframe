"""Network recovery: brings back the Wi-Fi of a frame that lost its connection.

The service checks the internet connection every minute and gives every result
to :meth:`NetworkRecovery.check`. When the connection has been down for
``network_recovery_after`` minutes (``network_recovery`` on, the default) and the
frame's own Wi-Fi doesn't work (:func:`epiframe.core.wifi.link_state`: not
connected, or the router doesn't answer), it restarts the Wi-Fi, and again while
it stays broken, each time after twice the time of the previous wait (10, 20,
40 minutes), at most :data:`MAX_WAIT` apart. A router without internet is not
the frame's problem: nothing is restarted while the Wi-Fi works (logged once,
when the state of the Wi-Fi changes).

With ``network_reboot`` on (off by default) the Raspberry Pi reboots when the
Wi-Fi still doesn't work after :data:`REBOOT_AFTER` restarts, at most once in
:data:`REBOOT_UPTIME` (the time since boot: no reboot loop when the Wi-Fi never
comes back).

The recovery starts only after the connection worked once since the service
started: a frame without network (photos from a local folder only) is never
restarted.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from epiframe.core import system, wifi
from epiframe.core.logs import get_logger
from epiframe.core.wifi import LinkState

REBOOT_AFTER = 3  # Wi-Fi restarts before a reboot
REBOOT_UPTIME = timedelta(hours=6)  # the least time since boot for a reboot
MINUTE = 60  # seconds
MAX_WAIT = 60 * MINUTE  # the longest time between two restarts (unless set longer)
MAX_DOUBLINGS = 10  # enough to reach MAX_WAIT from a minute

ROUTER_OFFLINE = "No internet connection, but the Wi-Fi works: waiting for the router"
RESTARTING = (
    "No internet connection for {} minutes and the Wi-Fi doesn't work:"
    " restarting it (attempt {})"
)
REBOOTING = "The Wi-Fi doesn't work after {} restarts: rebooting the Raspberry Pi"
RECOVERED = "The internet connection is back after {} Wi-Fi restarts"

log = get_logger("recovery")


@dataclass(frozen=True)
class RecoverySettings:
    """The ``network_recovery*`` / ``network_reboot`` settings."""

    enabled: bool = True
    minutes: int = 10
    reboot: bool = False


@dataclass
class System:
    """What the recovery uses of the system (replaceable in tests)."""

    link_state: Callable[[], LinkState] = wifi.link_state
    restart_wifi: Callable[[Callable[[float], object]], bool] = wifi.restart_wifi
    reboot: Callable[[], bool] = system.reboot
    uptime: Callable[[], timedelta | None] = system.uptime
    clock: Callable[[], float] = time.monotonic


class NetworkRecovery:
    """Restarts the Wi-Fi (and reboots) by the results of the internet checks;
    ``pause`` waits between turning the Wi-Fi off and on."""

    def __init__(
        self, pause: Callable[[float], object], system_: System | None = None
    ) -> None:
        self.pause = pause
        self.system = system_ or System()
        self.seen_online = False
        self.offline_since: float | None = None  # monotonic times
        self.last_action: float | None = None
        self.restarts = 0
        self.link: LinkState | None = None  # found by the last action

    def check(self, online: bool, settings: RecoverySettings) -> None:
        """Act on the result of an internet check."""
        if online or not settings.enabled:
            self._reset(online)
            return
        minutes = self._due(settings)
        if minutes is not None:
            self._recover(settings, minutes)

    def _due(self, settings: RecoverySettings) -> int | None:
        """The minutes without the connection when the set time passed since the
        outage started (or since the last action), otherwise ``None``."""
        now = self.system.clock()
        start = self.offline_since = (
            now if self.offline_since is None else self.offline_since
        )
        since = start if self.last_action is None else self.last_action
        if not self.seen_online or now - since < self._wait(settings):
            return None
        self.last_action = now
        return round((now - start) / MINUTE)

    def _wait(self, settings: RecoverySettings) -> int:
        """Seconds to the next action: the set time, doubled after every restart,
        up to :data:`MAX_WAIT` (or the set time if longer)."""
        wait = settings.minutes * MINUTE
        doubled = wait << min(self.restarts, MAX_DOUBLINGS)
        return min(doubled, max(wait, MAX_WAIT))

    def _reset(self, online: bool) -> None:
        if online and self.restarts:
            log.info(RECOVERED.format(self.restarts))
        self.seen_online = self.seen_online or online
        self.offline_since = self.last_action = self.link = None
        self.restarts = 0

    def _recover(self, settings: RecoverySettings, minutes: int) -> None:
        """Restart the Wi-Fi or reboot if the Wi-Fi doesn't work."""
        state = self.system.link_state()
        if state is LinkState.WORKS and self.link is not LinkState.WORKS:
            log.info(ROUTER_OFFLINE)
        elif state is LinkState.BROKEN:
            self._fix(settings, minutes)
        self.link = state

    def _fix(self, settings: RecoverySettings, minutes: int) -> None:
        if settings.reboot and self._may_reboot():
            log.warning(REBOOTING.format(self.restarts))
            self.system.reboot()
            return
        self.restarts += 1
        log.warning(RESTARTING.format(minutes, self.restarts))
        self.system.restart_wifi(self.pause)

    def _may_reboot(self) -> bool:
        """After :data:`REBOOT_AFTER` restarts, :data:`REBOOT_UPTIME` after boot."""
        uptime = self.system.uptime()
        return (
            self.restarts >= REBOOT_AFTER
            and uptime is not None
            and uptime >= REBOOT_UPTIME
        )
