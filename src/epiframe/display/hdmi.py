"""HDMI/Composite display: the photo is shown full screen by ``fbi`` on a console.

Power control of the screen (``control_display_power``) uses two mechanisms,
because none works everywhere:

- ``vcgencmd display_power`` — firmware graphics driver (Raspberry Pi OS up to
  Bullseye without KMS); under the KMS driver (default since Bookworm) it does
  nothing;
- framebuffer blanking (``/sys/class/graphics/fb0/blank``) — powers the monitor
  down (DPMS) through the DRM framebuffer emulation under KMS, as long as no
  desktop (X/Wayland) owns the screen.

Both are tried; failures are ignored (the screen just stays on). The state comes
from ``vcgencmd`` when it knows it, else it is the last state that was set.

``fbi`` must take over the console (``/dev/tty<N>`` is ``root:tty 0620`` and
switching to it needs root), so it runs as root: through ``sudo -n`` for the
service user and the ``epiframe`` commands, allowed without a password for
``fbi`` and ``pkill -KILL -x fbi`` by the sudoers rule of the installer (a
viewer of another name runs as it is). A viewer that ends at
once with an error (no console, no sudoers rule) raises :class:`DisplayError`
with its message; a running one shows the photo until the next one.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import IO

from epiframe.core.logs import get_logger
from epiframe.core.system import privileged
from epiframe.display.base import Capability, DisplayError

log = get_logger("display")

VCGENCMD = "vcgencmd"
FRAMEBUFFER_BLANK = Path("/sys/class/graphics/fb0/blank")
UNBLANK = "0"
POWERDOWN = "4"  # FB_BLANK_POWERDOWN
COMMAND_TIMEOUT = 10
# seconds: a viewer that can't take over the console ends within this time
START_CHECK = 2
SUDO_VIEWER = "fbi"  # the viewer the sudoers rule allows as root


class HdmiDisplay:
    """Shows photos with ``fbi`` on virtual terminal ``tty``."""

    # a "partial refresh" (the status icons) is a new image like any other
    capabilities = frozenset({Capability.FULL, Capability.PARTIAL})
    refreshes = 1

    def __init__(self, viewer: str, tty: int):
        self._viewer = viewer
        self._tty = tty

    def show(self, path: Path | str) -> None:
        # the previous fbi keeps running (it shows the old photo), stop it first;
        # pkill matches the process name (at most 15 characters)
        stop = self._as_root(["pkill", "-KILL", "-x", Path(self._viewer).name[:15]])
        command = self._as_root(
            [self._viewer, "-vt", str(self._tty), "-noverbose", "-a", str(path)]
        )
        try:
            subprocess.run(  # noqa: S603 - fixed command, no shell
                stop,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=COMMAND_TIMEOUT,
            )
            # a file, not a pipe: the viewer keeps its stderr while it runs
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(  # noqa: S603 - the viewer from the config
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=errors,
                    start_new_session=True,  # keeps showing after ePiframe exits
                )
                self._check_started(process, errors)
        except (OSError, subprocess.SubprocessError) as error:
            raise DisplayError(f"Can't start {self._viewer}: {error}") from error

    def _as_root(self, command: list[str]) -> list[str]:
        """``command`` as root for ``fbi`` (the sudoers rule), else as it is."""
        if Path(self._viewer).name == SUDO_VIEWER:
            return privileged(command)
        return command

    def _check_started(
        self, process: "subprocess.Popen[bytes]", errors: IO[bytes]
    ) -> None:
        """Raise ``DisplayError`` with the last error line of a viewer that
        ended at once with an error (e.g. "access /dev/tty1: Permission
        denied", or sudo without the rule)."""
        try:
            code = process.wait(START_CHECK)
        except subprocess.TimeoutExpired:
            return  # it runs: it shows the photo
        if code:
            errors.seek(0)
            lines = errors.read().decode(errors="replace").strip().splitlines()
            message = lines[-1] if lines else "no message"
            raise DisplayError(f"{self._viewer} failed (exit code {code}): {message}")

    def show_partial(self, path: Path | str, previous: Path | str) -> None:
        self.show(path)


class HdmiPower:
    """Turns the HDMI screen on and off."""

    def __init__(
        self,
        vcgencmd: str | None = None,
        blank: Path = FRAMEBUFFER_BLANK,
    ):
        self._vcgencmd = vcgencmd or shutil.which(VCGENCMD)
        self._blank = blank
        self._last: bool | None = None

    def set(self, on: bool) -> None:
        self._vcgencmd_run("1" if on else "0")
        try:
            self._blank.write_text(UNBLANK if on else POWERDOWN)
        except OSError as error:
            log.debug(f"Framebuffer blanking not available: {error}")
        self._last = on

    def state(self) -> bool | None:
        """Return whether the screen is on (``None`` when unknown)."""
        value = self._vcgencmd_run()
        if value in ("0", "1"):
            return value == "1"
        return self._last

    def _vcgencmd_run(self, *arguments: str) -> str | None:
        # vcgencmd display_power [0|1] prints "display_power=<state>"
        if self._vcgencmd is None:
            return None
        try:
            result = subprocess.run(  # noqa: S603 - fixed command, no shell
                [self._vcgencmd, "display_power", *arguments],
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            log.debug(f"vcgencmd failed: {error}")
            return None
        return result.stdout.strip().rpartition("=")[2]
