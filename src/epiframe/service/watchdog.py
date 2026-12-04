"""systemd notifications and the watchdog of the service.

The service unit has ``Type=notify`` and ``WatchdogSec``: systemd waits for
``READY=1`` after the start and then expects ``WATCHDOG=1`` at least every
``WatchdogSec`` seconds, otherwise it kills the service and starts it again
(``Restart=on-failure``). :class:`Watchdog` sends it from its own thread only
while the service is healthy (:meth:`epiframe.service.daemon.Service.health`),
so a thread that died or a photo change that hangs past every time limit ends
in a restart instead of a frame that silently stops changing photos.

The notification is one datagram to the socket in ``$NOTIFY_SOCKET`` (the
protocol of ``sd_notify``; no new dependency). Without the variable (a terminal,
tests, a unit without ``Type=notify``) nothing is sent.
"""

import os
import socket
import threading
from collections.abc import Callable, Mapping

from epiframe.core.logs import get_logger

READY = "READY=1"
STOPPING = "STOPPING=1"
ALIVE = "WATCHDOG=1"
UNHEALTHY = "The service is not healthy ({}): systemd will restart it"
HEALTHY_AGAIN = "The service is healthy again"

log = get_logger("service")


def notify(message: str, environ: Mapping[str, str] = os.environ) -> bool:
    """Send ``message`` to systemd; return whether it was sent."""
    address = environ.get("NOTIFY_SOCKET", "")
    if not address:
        return False
    if address.startswith("@"):  # an abstract socket
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as connection:
            connection.connect(address)
            connection.sendall(message.encode())
    except OSError as error:
        log.warning(f"Error notifying systemd ({message}): {error}")
        return False
    return True


def watchdog_interval(
    environ: Mapping[str, str] = os.environ, pid: int | None = None
) -> float | None:
    """Seconds between the ``WATCHDOG=1`` notifications (half the time systemd
    waits), or ``None`` when systemd doesn't watch this process."""
    try:
        microseconds = int(environ.get("WATCHDOG_USEC", "0"))
        watched = int(environ.get("WATCHDOG_PID", "0"))
    except ValueError:
        return None
    if microseconds <= 0 or watched not in (0, os.getpid() if pid is None else pid):
        return None
    return microseconds / 2_000_000


class Watchdog:
    """Sends ``WATCHDOG=1`` every ``interval`` seconds while ``health()``
    returns ``None`` (otherwise the problem), until ``stopping`` is set."""

    def __init__(
        self,
        interval: float,
        health: Callable[[], str | None],
        stopping: threading.Event,
        send: Callable[[str], bool] = notify,
    ) -> None:
        self.interval = interval
        self.health = health
        self.stopping = stopping
        self.send = send
        self.problem: str | None = None

    def run(self) -> None:
        while not self.stopping.is_set():
            self.check()
            self.stopping.wait(self.interval)

    def check(self) -> None:
        """Notify systemd if healthy; log a change of the health."""
        try:
            problem = self.health()
        except Exception as error:  # a broken check must not hide a sick service
            problem = f"error checking the health: {error}"
        if problem is None:
            if self.problem is not None:
                log.info(HEALTHY_AGAIN)
            self.send(ALIVE)
        elif self.problem is None:
            log.error(UNHEALTHY.format(problem))
        self.problem = problem
