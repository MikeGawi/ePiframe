"""The support bundle: one ZIP file to attach to a GitHub issue.

It holds the diagnostics, facts about the system and the installation, the
configuration of the frame and of its plugins **without secrets**, the ePiframe
log of the last days and the end of the service's system journal. Hidden in the
configuration: entries of the password type and entries named like keys, tokens,
passwords and secrets (of ePiframe and of the plugins), the coordinates of the
weather stamp (only whether they are set stays) and the Telegram chat ids (only
their number stays).
"""

import dataclasses
import gzip
import io
import json
import platform
import re
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from importlib import metadata
from pathlib import Path

from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.config.property import PropertyType
from epiframe.core import system
from epiframe.diagnostics.doctor import lines
from epiframe.diagnostics.model import Report
from epiframe.plugins.base import Plugin
from epiframe.version import VERSION

LOG_DAYS = 7  # the log of today and of the days before
JOURNAL_LINES = 1000
TEXT_COLUMNS = 100  # width of diagnostics.txt
HIDDEN = "<hidden>"
SECRET_NAME = re.compile(r"key|token|password|passw|secret", re.IGNORECASE)
SECRET_TYPES = (PropertyType.STRING, PropertyType.PASSWORD)
OS_RELEASE = Path("/etc/os-release")
MODEL_FILE = Path("/proc/device-tree/model")
LIBRARIES = ("waveshare_epd", "inky")  # copied by the installer into lib/
GIBIBYTE = 1024**3

Journal = Callable[[], str | None]

README = """\
ePiframe support bundle
=======================

Made {created} by ePiframe {version}. Attach it to an issue on
https://github.com/MikeGawi/ePiframe/issues - please look through the files
first: the logs name your photo files and folders.

diagnostics.txt   the checks of `epiframe doctor` (diagnostics.json: the same as JSON)
system.txt        the device, the system, Python, the installed packages, the plugins
config.cfg        the configuration of the frame
plugins/*.cfg     the configuration of every plugin
logs/             the ePiframe log of the last {days} days{journal}

Hidden in the configuration files: passwords, keys, tokens and secrets, the
coordinates of the weather stamp (lat/lon: only whether they are set) and the
Telegram chat ids (only how many there are).
"""
JOURNAL_FILE_TEXT = (
    "\njournal.txt       the end of the system journal of the ePiframe service"
)
NO_JOURNAL_TEXT = (
    "\n(no journal.txt: the system journal of the service can't be read by the"
    "\nuser of the frame, or the frame doesn't run as a system service)"
)


# ---------------------------------------------------------------- configuration


def chat_ids(value: str) -> str:
    count = len([item for item in value.split(",") if item.strip()])
    return f"<{count} chat id{'s' * (count != 1)}>"


# entries shown as a summary of their value
SUMMARIES: dict[str, Callable[[str], str]] = {
    "lat": lambda _: "<set>",
    "lon": lambda _: "<set>",
    "chat_id": chat_ids,
    "notify_chat_id": chat_ids,
}


def hidden_value(config: ConfigBase, name: str) -> str:
    """The value of ``name`` as the bundle shows it."""
    value = config.get(name)
    if not value.strip():
        return value
    if name in SUMMARIES:
        return SUMMARIES[name](value)
    return HIDDEN if is_secret(config, name) else value


def is_secret(config: ConfigBase, name: str) -> bool:
    """A password entry, or a text entry named like a key, token, ..."""
    kind = config.get_property(name).type
    if kind == PropertyType.PASSWORD:
        return True
    return kind in SECRET_TYPES and SECRET_NAME.search(name) is not None


def redacted(config: ConfigBase) -> str:
    """The configuration as an INI file without the secrets."""
    text = []
    for section in config.get_sections():
        text.append(f"[{section}]")
        text += [
            f"{name}={hidden_value(config, name)}"
            for name in config.get_section_properties(section)
        ]
        text.append("")
    return "\n".join(text)


# ----------------------------------------------------------------------- system


def _first_line(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip("\x00\n").splitlines()[0]
    except (OSError, IndexError):
        return "-"


def os_name(path: Path = OS_RELEASE) -> str:
    """``PRETTY_NAME`` of ``/etc/os-release``."""
    try:
        text = path.read_text()
    except OSError:
        return "-"
    for line in text.splitlines():
        name, _, value = line.partition("=")
        if name == "PRETTY_NAME":
            return value.strip().strip('"')
    return "-"


def library_commits(directory: str | None = None) -> list[str]:
    """The commits of the display libraries the installer copied."""
    folder = Path(directory or paths.LIBRARY_DIR)
    return [f"{name}: {_first_line(folder / f'.{name}.commit')}" for name in LIBRARIES]


def packages() -> list[str]:
    """The Python packages of the environment, ``name==version``."""
    found = {
        f"{dist.metadata['Name']}=={dist.version}" for dist in metadata.distributions()
    }
    return sorted(found, key=str.lower)


def plugin_lines(plugins: Sequence[Plugin]) -> list[str]:
    if not plugins:
        return ["(none)"]
    return [
        f"{plugin.name} ({plugin.folder}) by {plugin.author or '-'}:"
        f" {'enabled' if plugin.enabled else 'disabled'}"
        for plugin in plugins
    ]


def _usage(usage: system.Usage | None) -> str:
    if usage is None:
        return "-"
    return f"{usage.used / GIBIBYTE:.2f} of {usage.total / GIBIBYTE:.2f} GiB"


def facts(config: ConfigBase) -> dict[str, str]:
    """The device, the system and the installation."""
    memory = system.memory()
    uptime = system.uptime()
    return {
        "ePiframe": VERSION,
        "Device": _first_line(MODEL_FILE),
        "System": os_name(),
        "Kernel": f"{platform.release()} {platform.machine()}",
        "Python": f"{platform.python_version()} ({sys.executable})",
        "Configuration": paths.CONFIG_FILE,
        "Data": str(Path(paths.USERS_DB_FILE).parent),
        "Uptime": str(uptime) if uptime is not None else "-",
        "Memory": _usage(memory.ram if memory else None),
        "Disk": _usage(system.disk_usage(Path(config.get("photo_db_file")).parent)),
        "Throttled": _throttled(),
    }


def system_text(config: ConfigBase, plugins: Sequence[Plugin]) -> str:
    values = facts(config)
    width = max(map(len, values))
    text = [f"{name + ':':<{width + 1}} {value}" for name, value in values.items()]
    sections = (
        ("Display libraries", library_commits()),
        ("Plugins", plugin_lines(plugins)),
        ("Python packages", packages()),
    )
    for title, items in sections:
        text += ["", title, *(f"  {item}" for item in items)]
    return "\n".join(text) + "\n"


def _throttled() -> str:
    state = system.throttled()
    if state is None:
        return "-"
    return f"now {state.now.value:#x}, since boot {state.since_boot.value:#x}"


# ------------------------------------------------------------------------- logs


def log_files(log_file: str, days: int = LOG_DAYS) -> list[tuple[str, bytes]]:
    """The log of today and the rotated logs of the days before (unzipped),
    as ``(name, content)``, the oldest first."""
    path = Path(log_file)
    rotated = sorted(path.parent.glob(f"{path.name}.*.gz"))[-(days - 1) :]
    files = [(item.name.removesuffix(".gz"), _gunzip(item)) for item in rotated]
    if path.is_file():
        files.append((path.name, path.read_bytes()))
    return [(name, content) for name, content in files if content is not None]


def _gunzip(path: Path) -> bytes | None:
    try:
        return gzip.decompress(path.read_bytes())
    except (OSError, EOFError):
        return None


def journal() -> str | None:
    """The end of the system journal of the service; ``None`` if it can't be
    read (no systemd, not allowed: the user is not in ``systemd-journal``)."""
    command = [
        "journalctl",
        "--unit",
        system.SERVICE,
        "--lines",
        str(JOURNAL_LINES),
        "--no-pager",
        "--output",
        "short-iso",
        "--quiet",  # no hint about the journals the user can't read
    ]
    text = system.output(command)
    return text if text and text.strip() else None


# ----------------------------------------------------------------------- bundle


def file_name(now: float | None = None) -> str:
    moment = datetime.fromtimestamp(time.time() if now is None else now)
    return f"epiframe-support-{moment:%Y%m%d-%H%M%S}.zip"


def _readme(report: Report, journal_text: str | None) -> str:
    created = datetime.fromtimestamp(report.time).strftime("%Y-%m-%d %H:%M")
    return README.format(
        created=created,
        version=VERSION,
        days=LOG_DAYS,
        journal=JOURNAL_FILE_TEXT if journal_text else NO_JOURNAL_TEXT,
    )


def _plugin_files(plugins: Iterable[Plugin]) -> list[tuple[str, str]]:
    return [
        (f"plugins/{plugin.folder}.cfg", redacted(plugin.config)) for plugin in plugins
    ]


def _log_entries(log_file: str) -> list[tuple[str, bytes]]:
    return [(f"logs/{name}", content) for name, content in log_files(log_file)]


def save(data: bytes, target: Path) -> Path:
    """Write the bundle to ``target``; to the temporary folder when the user of
    the frame can't write there (the DEB package's user in another user's
    folder). Return where it is."""
    try:
        target.write_bytes(data)
    except PermissionError:
        target = Path(tempfile.gettempdir(), target.name)
        target.write_bytes(data)
    return target


def build(
    config: ConfigBase,
    plugins: Sequence[Plugin],
    report: Report,
    read_journal: Journal = journal,
) -> bytes:
    """The ZIP file of the support bundle."""
    journal_text = read_journal()
    files: list[tuple[str, str | bytes]] = [
        ("README.txt", _readme(report, journal_text)),
        ("diagnostics.txt", "\n".join(lines(report, TEXT_COLUMNS)) + "\n"),
        ("diagnostics.json", json.dumps(dataclasses.asdict(report), indent=2) + "\n"),
        ("system.txt", system_text(config, plugins)),
        ("config.cfg", redacted(config)),
        *_plugin_files(plugins),
        *_log_entries(config.get("log_files")),
    ]
    if journal_text:
        files.append(("journal.txt", journal_text))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(name, content)
    return buffer.getvalue()
