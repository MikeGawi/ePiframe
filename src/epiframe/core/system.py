"""The system the frame runs on: information and power commands (no shell).

The information is read straight from ``/proc`` and ``/sys``; every reader returns
``None`` when it is not available (other OS, a missing or unreadable file), so
callers can show what they have.

The commands (reboot, power off, restart of the ePiframe service) run
``systemctl`` with an argument list. The service runs as a normal user (the one
who installed ePiframe, or ``epiframe`` of the DEB package): those commands go
through ``sudo -n`` (never asks), allowed without a password by the sudoers rule
of the installer (``/etc/sudoers.d/epiframe``).
"""

import enum
import os
import shutil
import signal
import subprocess
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from epiframe.core.logs import get_logger

PROC_DIR = Path("/proc")
THERMAL_FILE = Path("/sys/class/thermal/thermal_zone0/temp")
DEV_DIR = Path("/dev")

KIBIBYTE = 1024

SERVICE = "ePiframe.service"
SYSTEMCTL = "systemctl"
TIMEDATECTL = "timedatectl"
VCGENCMD = "vcgencmd"
COMMAND_TIMEOUT = 30
# where the system tools are, also for users whose PATH lacks the sbin folders
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
YES_NO = {"yes": True, "no": False}

log = get_logger("system")


@dataclass(frozen=True)
class Usage:
    """Used and total amount of memory or swap, in bytes."""

    used: int
    total: int

    @property
    def percent(self) -> int:
        return round(self.used * 100 / self.total) if self.total else 0


@dataclass(frozen=True)
class Memory:
    ram: Usage
    swap: Usage


@dataclass(frozen=True)
class CpuTimes:
    """Time the CPUs spent since boot (``/proc/stat``, clock ticks)."""

    busy: int
    total: int

    def percent_since(self, previous: "CpuTimes") -> float | None:
        """CPU usage between ``previous`` and these times, in percent."""
        total = self.total - previous.total
        if total <= 0:
            return None
        return (self.busy - previous.busy) * 100 / total


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


def _meminfo(text: str) -> dict[str, int]:
    """``/proc/meminfo`` as ``{name: bytes}`` (values are in kB there)."""
    values = {}
    for line in text.splitlines():
        name, _, value = line.partition(":")
        fields = value.split()
        if fields and fields[0].isdigit():
            values[name] = int(fields[0]) * KIBIBYTE
    return values


def memory(proc: Path = PROC_DIR) -> Memory | None:
    """RAM (``MemTotal - MemAvailable`` used, as ``free``) and swap usage."""
    text = _read(proc / "meminfo")
    if text is None:
        return None
    values = _meminfo(text)
    try:
        ram = Usage(values["MemTotal"] - values["MemAvailable"], values["MemTotal"])
    except KeyError:
        return None
    swap_total = values.get("SwapTotal", 0)
    swap = Usage(swap_total - values.get("SwapFree", swap_total), swap_total)
    return Memory(ram, swap)


def uptime(proc: Path = PROC_DIR) -> timedelta | None:
    """Time since boot, in whole seconds."""
    text = _read(proc / "uptime")
    try:
        return timedelta(seconds=int(float((text or "").split()[0])))
    except (IndexError, ValueError):
        return None


def running_for(pattern: str, proc: Path = PROC_DIR) -> list[timedelta]:
    """How long each process whose command line contains ``pattern`` runs."""
    up = uptime(proc)
    if up is None:
        return []
    ages = (_process_age(folder, pattern, up) for folder in _processes(proc))
    return [age for age in ages if age is not None]


def _processes(proc: Path) -> list[Path]:
    try:
        return [folder for folder in proc.iterdir() if folder.name.isdigit()]
    except OSError:
        return []


def _process_age(folder: Path, pattern: str, up: timedelta) -> timedelta | None:
    """The age of the process in ``folder`` if its command line has ``pattern``."""
    try:
        command = (folder / "cmdline").read_bytes().replace(b"\0", b" ").decode()
        # the fields after the command name (it may contain spaces); the start
        # time (clock ticks after boot) is field 22, the 20th of them
        fields = (folder / "stat").read_text().rpartition(")")[2].split()
        started = int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, UnicodeDecodeError, IndexError, ValueError):
        return None
    if pattern not in command:
        return None
    return max(up - timedelta(seconds=started), timedelta())


def load_average(proc: Path = PROC_DIR) -> tuple[float, float, float] | None:
    """System load averaged over 1, 5 and 15 minutes."""
    text = _read(proc / "loadavg")
    try:
        one, five, fifteen = (float(value) for value in (text or "").split()[:3])
    except ValueError:
        return None
    return one, five, fifteen


def _cpu_ticks(text: str) -> list[int]:
    """user nice system idle iowait irq softirq steal of all CPUs (guest is in
    user); empty if ``text`` is not ``/proc/stat``."""
    fields = (text.splitlines() or [""])[0].split()
    if fields[:1] != ["cpu"]:
        return []
    try:
        return [int(value) for value in fields[1:9]]
    except ValueError:
        return []


def cpu_times(proc: Path = PROC_DIR) -> CpuTimes | None:
    """All CPUs together; idle and I/O wait count as not busy."""
    ticks = _cpu_ticks(_read(proc / "stat") or "")
    if not ticks:
        return None
    idle = sum(ticks[3:5])
    return CpuTimes(sum(ticks) - idle, sum(ticks))


def disk_usage(path: Path) -> Usage | None:
    """Used and total space of the file system holding ``path``."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return Usage(usage.used, usage.total)


def temperature(path: Path = THERMAL_FILE) -> float | None:
    """CPU temperature in degrees Celsius (the kernel reports millidegrees)."""
    text = _read(path)
    try:
        return int((text or "").strip()) / 1000
    except ValueError:
        return None


def fahrenheit(celsius: float) -> float:
    return celsius * 1.8 + 32


def degrees(celsius: float, *, metric: bool) -> str:
    """E.g. ``48.3°C`` or ``118.9°F``."""
    value, unit = (celsius, "C") if metric else (fahrenheit(celsius), "F")
    return f"{value:.1f}\N{DEGREE SIGN}{unit}"


def tool(name: str) -> str | None:
    """The path of the system tool ``name``, ``None`` if it isn't installed."""
    search = os.pathsep.join(filter(None, (os.environ.get("PATH"), SYSTEM_PATH)))
    return shutil.which(name, path=search)


def output(command: list[str]) -> str | None:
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


def systemd_property(name: str, unit: str | None = None) -> str | None:
    """A property of the systemd ``unit`` (of systemd itself without one),
    ``None`` without systemd."""
    command = [SYSTEMCTL, "show", "--property", name, "--value"]
    text = output(command + ([unit] if unit else []))
    return None if text is None else text.strip()


def clock_synchronized() -> bool | None:
    """Whether the clock is synchronised over the network (NTP); ``None`` if
    systemd can't tell."""
    command = [TIMEDATECTL, "show", "--property", "NTPSynchronized", "--value"]
    return YES_NO.get((output(command) or "").strip())


class Throttling(enum.IntFlag):
    """Bits of ``vcgencmd get_throttled`` (Raspberry Pi firmware): the state now;
    the same bits shifted by :data:`SINCE_BOOT` tell what happened since boot."""

    UNDER_VOLTAGE = 0x1
    CAPPED = 0x2  # ARM frequency capped
    THROTTLED = 0x4
    SOFT_LIMIT = 0x8  # soft temperature limit


SINCE_BOOT = 16
THROTTLING_BITS = 0xF


@dataclass(frozen=True)
class Throttled:
    """Under-voltage and throttling of a Raspberry Pi."""

    now: Throttling
    since_boot: Throttling

    @classmethod
    def parse(cls, text: str) -> "Throttled | None":
        """From ``throttled=0x50005``; ``None`` for anything else."""
        name, _, value = text.strip().partition("=")
        try:
            flags = int(value, 16)
        except ValueError:
            return None
        if name != "throttled":
            return None
        return cls(
            Throttling(flags & THROTTLING_BITS),
            Throttling(flags >> SINCE_BOOT & THROTTLING_BITS),
        )


def throttled() -> Throttled | None:
    """Under-voltage and throttling now and since boot; ``None`` without the
    Raspberry Pi firmware tools (or no access to them: the ``video`` group)."""
    path = tool(VCGENCMD)
    text = output([path, "get_throttled"]) if path else None
    return None if text is None else Throttled.parse(text)


def has_devices(pattern: str, dev_dir: Path = DEV_DIR) -> bool:
    """Whether a device node matching ``pattern`` exists, e.g. ``i2c-*``."""
    return any(dev_dir.glob(pattern))


def privileged(command: list[str]) -> list[str]:
    """``command`` as root: itself for root, else through ``sudo -n``."""
    return command if os.geteuid() == 0 else ["sudo", "-n", *command]


def run(command: list[str], *, stopped_too: bool = False) -> bool:
    """Run ``command``; return whether it succeeded (a failure is logged).
    ``stopped_too``: it stops this service, so its own end by SIGTERM is no
    failure (systemd stops every process of the service, the command too)."""
    try:
        result = subprocess.run(  # noqa: S603 - argument list, no shell
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as error:
        log.error(f"Can't run {' '.join(command)}: {error}")
        return False
    succeeded = _succeeded(result.returncode, stopped_too)
    if not succeeded:
        message = result.stderr.strip() or f"exit code {result.returncode}"
        log.error(f"{' '.join(command)} failed: {message}")
    return succeeded


def _succeeded(code: int, stopped_too: bool) -> bool:
    return code == 0 or (stopped_too and code == -signal.SIGTERM)


def service_running(service: str = SERVICE) -> bool:
    """Return whether the systemd ``service`` is active."""
    command = [SYSTEMCTL, "is-active", "--quiet", service]
    try:
        result = subprocess.run(  # noqa: S603 - argument list, no shell
            command, capture_output=True, check=False, timeout=COMMAND_TIMEOUT
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def reboot() -> bool:
    return run(privileged([SYSTEMCTL, "reboot"]))


def power_off() -> bool:
    return run(privileged([SYSTEMCTL, "poweroff"]))


def restart_service(service: str = SERVICE) -> bool:
    # --no-block: the service may restart itself (WebUI, Telegram bot), don't
    # wait for the job that stops this very process
    command = privileged([SYSTEMCTL, "--no-block", "restart", service])
    return run(command, stopped_too=service == SERVICE)
