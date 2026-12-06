import gzip
import io
import json
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigProperty, PropertyType
from epiframe.core import system
from epiframe.core.system import Throttled, Throttling, Usage
from epiframe.diagnostics import bundle
from epiframe.diagnostics.bundle import (
    build,
    file_name,
    hidden_value,
    journal,
    library_commits,
    log_files,
    os_name,
    packages,
    plugin_lines,
    redacted,
    save,
    system_text,
)
from epiframe.diagnostics.model import Level, Report, Result
from epiframe.plugins.base import Plugin, PluginConfig
from epiframe.version import VERSION

REPORT = Report(
    VERSION,
    1764946000,
    Level.WARNING,
    [Result("Network", "Wi-Fi power saving", Level.WARNING, "On", "Turn it off.")],
)


@dataclass
class FakePlugin:
    name: str
    folder: str
    author: str = ""
    enabled: bool = True
    config: object = field(default=None)


def plugin(**fields: object) -> Plugin:
    return cast(Plugin, FakePlugin(**fields))  # type: ignore[arg-type]


@pytest.fixture
def plugin_config(tmp_path: Path) -> PluginConfig:
    folder = tmp_path / "plugin"
    (folder / "default").mkdir(parents=True)
    (folder / "default" / "config.default").write_text(
        "[General]\nis_enabled=1\napi_key=abc\nsecret_word=\npassword=pw\n"
        "key_file=key.json\ncity=Paris\n"
    )
    return PluginConfig(
        folder,
        [
            ConfigProperty("is_enabled", PropertyType.BOOLEAN),
            ConfigProperty("password", PropertyType.PASSWORD),
            ConfigProperty("key_file", PropertyType.FILE),
        ],
    )


# ---------------------------------------------------------------- configuration


def test_redacted_secrets(config: ConfigManager) -> None:
    for name, value in {
        "apikey": "weather-key",
        "token": "1:telegram",
        "lat": "52.1",
        "lon": "21.0",
        "chat_id": "111, 222,",
        "drive_folders": "folder-id-0001",
    }.items():
        config.set(name, value)

    text = redacted(config)

    assert "apikey=<hidden>\n" in text
    assert "token=<hidden>\n" in text
    assert "lat=<set>\nlon=<set>\n" in text
    assert "chat_id=<2 chat ids>\n" in text
    assert "drive_folders=folder-id-0001\n" in text
    assert "drive_key_file=drive_key.json\n" in text  # a file name, not a key
    assert "weather-key" not in text
    assert "telegram" not in text
    assert text.startswith("[Sources]\nuse_local=1\n")
    assert "\n[Display]\n" in text


def test_redacted_empty_values_stay_empty(config: ConfigManager) -> None:
    text = redacted(config)

    assert "apikey=\n" in text
    assert "lat=\n" in text
    assert "chat_id=\n" in text


def test_one_chat_id(config: ConfigManager) -> None:
    config.set("chat_id", "111")

    assert hidden_value(config, "chat_id") == "<1 chat id>"


def test_redacted_plugin_config(plugin_config: PluginConfig) -> None:
    assert redacted(plugin_config) == (
        "[General]\nis_enabled=1\napi_key=<hidden>\nsecret_word=\n"
        "password=<hidden>\nkey_file=key.json\ncity=Paris\n"
    )


# ----------------------------------------------------------------------- system


def test_os_name(tmp_path: Path) -> None:
    path = tmp_path / "os-release"
    path.write_text('NAME="Debian"\nPRETTY_NAME="Raspberry Pi OS (trixie)"\n')

    assert os_name(path) == "Raspberry Pi OS (trixie)"


def test_os_name_unknown(tmp_path: Path) -> None:
    (tmp_path / "os-release").write_text("NAME=Other\n")

    assert os_name(tmp_path / "os-release") == "-"
    assert os_name(tmp_path / "missing") == "-"


def test_library_commits(tmp_path: Path) -> None:
    (tmp_path / ".waveshare_epd.commit").write_text("d28b3c4\n")
    (tmp_path / ".inky.commit").write_text("")

    assert library_commits(str(tmp_path)) == ["waveshare_epd: d28b3c4", "inky: -"]


def test_packages() -> None:
    found = packages()

    assert any(item.startswith("Flask==") for item in found)
    assert found == sorted(found, key=str.lower)


def test_plugin_lines() -> None:
    assert plugin_lines([]) == ["(none)"]
    assert plugin_lines(
        [
            plugin(name="Clock", folder="clock", author="Me"),
            plugin(name="Other", folder="other", enabled=False),
        ]
    ) == ["Clock (clock) by Me: enabled", "Other (other) by -: disabled"]


def test_system_text(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    model = tmp_path / "model"
    model.write_text("Raspberry Pi Zero W Rev 1.1\x00")
    monkeypatch.setattr(bundle, "MODEL_FILE", model)
    monkeypatch.setattr(bundle, "os_name", lambda: "Raspberry Pi OS")
    monkeypatch.setattr(bundle, "packages", lambda: ["Flask==3.1"])
    gib = 1024**3
    monkeypatch.setattr(
        system,
        "memory",
        lambda: system.Memory(Usage(gib // 4, gib // 2), Usage(0, 0)),
    )
    monkeypatch.setattr(system, "disk_usage", lambda path: Usage(gib, 4 * gib))
    monkeypatch.setattr(
        system, "throttled", lambda: Throttled(Throttling(0), Throttling(5))
    )

    text = system_text(config, [plugin(name="Clock", folder="clock")])

    assert text.startswith(f"ePiframe:      {VERSION}\n")
    assert "Device:        Raspberry Pi Zero W Rev 1.1\n" in text
    assert "System:        Raspberry Pi OS\n" in text
    assert "Memory:        0.25 of 0.50 GiB\n" in text
    assert "Disk:          1.00 of 4.00 GiB\n" in text
    assert "Throttled:     now 0x0, since boot 0x5\n" in text
    assert "\nPlugins\n  Clock (clock) by -: enabled\n" in text
    assert text.endswith("\nPython packages\n  Flask==3.1\n")


def test_system_text_unknown(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(bundle, "MODEL_FILE", tmp_path / "missing")
    for name in ("memory", "uptime", "throttled"):
        monkeypatch.setattr(system, name, lambda: None)
    monkeypatch.setattr(system, "disk_usage", lambda path: None)

    text = system_text(config, [])

    values = dict(line.split(":", 1) for line in text.splitlines()[:11])
    for name in ("Device", "Uptime", "Memory", "Disk", "Throttled"):
        assert values[name].strip() == "-"


# ------------------------------------------------------------------------- logs


def write_logs(folder: Path, days: int) -> Path:
    log = folder / "ePiframe.log"
    log.write_text("today\n")
    for day in range(1, days + 1):
        rotated = folder / f"ePiframe.log.2026-11-{day:02d}.gz"
        rotated.write_bytes(gzip.compress(f"day {day}\n".encode()))
    return log


def test_log_files(tmp_path: Path) -> None:
    log = write_logs(tmp_path, 9)

    files = log_files(str(log))

    assert [name for name, _ in files] == [
        *(f"ePiframe.log.2026-11-{day:02d}" for day in range(4, 10)),
        "ePiframe.log",
    ]
    assert files[0][1] == b"day 4\n"
    assert files[-1][1] == b"today\n"


def test_log_files_skip_broken_ones(tmp_path: Path) -> None:
    log = write_logs(tmp_path, 1)
    (tmp_path / "ePiframe.log.2026-11-02.gz").write_bytes(b"not gzip")
    log.unlink()

    assert log_files(str(log)) == [("ePiframe.log.2026-11-01", b"day 1\n")]


def test_log_files_without_logs(tmp_path: Path) -> None:
    assert log_files(str(tmp_path / "logs" / "ePiframe.log")) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [("line\n", "line\n"), ("\n", None), (None, None)],
)
def test_journal(
    monkeypatch: pytest.MonkeyPatch, text: str | None, expected: str | None
) -> None:
    commands: list[list[str]] = []

    def output(command: list[str]) -> str | None:
        commands.append(command)
        return text

    monkeypatch.setattr(system, "output", output)

    assert journal() == expected
    assert commands[0][:3] == ["journalctl", "--unit", "ePiframe.service"]
    assert "--no-pager" in commands[0]


# ----------------------------------------------------------------------- bundle


def test_file_name() -> None:
    assert file_name(REPORT.time).startswith("epiframe-support-2025")
    assert file_name().startswith("epiframe-support-")
    assert file_name().endswith(".zip")


def test_save(tmp_path: Path) -> None:
    target = tmp_path / "bundle.zip"

    assert save(b"zip", target) == target
    assert target.read_bytes() == b"zip"


def test_save_without_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temporary))

    try:
        result = save(b"zip", folder / "bundle.zip")
    finally:
        folder.chmod(0o700)

    assert result == temporary / "bundle.zip"
    assert result.read_bytes() == b"zip"


def unzip(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name).decode() for name in archive.namelist()}


@pytest.fixture
def frame_files(
    config: ConfigManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ConfigManager:
    """Logs and a known system for :func:`build`."""
    (tmp_path / "logs").mkdir()
    write_logs(tmp_path / "logs", 0)
    monkeypatch.setattr(bundle, "system_text", lambda config, plugins: "system\n")
    config.set("apikey", "weather-key")
    return config


def test_build(frame_files: ConfigManager, plugin_config: PluginConfig) -> None:
    plugins = [plugin(name="Clock", folder="clock", config=plugin_config)]

    files = unzip(build(frame_files, plugins, REPORT, lambda: "journal\n"))

    assert list(files) == [
        "README.txt",
        "diagnostics.txt",
        "diagnostics.json",
        "system.txt",
        "config.cfg",
        "plugins/clock.cfg",
        "logs/ePiframe.log",
        "journal.txt",
    ]
    assert f"by ePiframe {VERSION}." in files["README.txt"]
    assert "journal.txt       the end of the system journal" in files["README.txt"]
    assert "[WARN] Wi-Fi power saving  On" in files["diagnostics.txt"]
    assert json.loads(files["diagnostics.json"])["level"] == "warning"
    assert files["system.txt"] == "system\n"
    assert "apikey=<hidden>" in files["config.cfg"]
    assert "weather-key" not in "".join(files.values())
    assert "api_key=<hidden>" in files["plugins/clock.cfg"]
    assert files["logs/ePiframe.log"] == "today\n"
    assert files["journal.txt"] == "journal\n"


def test_build_without_journal(frame_files: ConfigManager) -> None:
    files = unzip(build(frame_files, [], REPORT, lambda: None))

    assert "journal.txt" not in files
    assert "(no journal.txt:" in files["README.txt"]
