import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from epiframe.config import paths
from epiframe.core import system
from epiframe.service.frame import HELD, NEVER
from epiframe.service.status_console import (
    UNKNOWN,
    StatusConsole,
    published_update,
    status_lines,
)
from epiframe.version import VERSION
from epiframe.web.status import Status
from tests.epiframe.service.conftest import write_config

NOW = datetime(2026, 12, 5, 15, 10, 0).astimezone()
STATUS = Status(
    converted=0,
    original=0,
    load="0.50 0.25 0.12",
    mem="25%",
    service="Running",
    state="Idle",
    temp="48.3°C",
    update="at 15:20:10\nin 10 mins 10 secs",
    uptime="up 1 day",
    version="v2.1.0",
)


def publish(value: float | None, *, held: bool = False) -> None:
    folder = Path(paths.STATUS_FILE).parent
    folder.mkdir(exist_ok=True)
    Path(paths.STATUS_FILE).write_text(json.dumps({"next_update": value, "held": held}))


def test_published_update() -> None:
    publish((NOW + timedelta(minutes=10, seconds=10)).timestamp())

    assert published_update(NOW) == "at 15:20:10\nin 10 mins 10 secs"


def test_published_update_never() -> None:
    publish(None)

    assert published_update(NOW) == NEVER


def test_published_update_on_hold() -> None:
    publish(None, held=True)

    assert published_update(NOW) == HELD


def test_published_update_unknown() -> None:
    assert published_update() == UNKNOWN


@pytest.mark.parametrize(
    ("hour", "prefix"), [(15, "at 16:10:00"), (23, "2026-12-06 at 00:10:00")]
)
def test_published_update_now(mocker: MockerFixture, hour: int, prefix: str) -> None:
    now = NOW.replace(hour=hour)
    clock = mocker.patch("epiframe.service.status_console.datetime")
    clock.now.return_value = now
    publish((now + timedelta(hours=1)).timestamp())

    assert published_update() == f"{prefix}\nin 1 hours 0 mins 0 secs"


def test_status_lines() -> None:
    assert status_lines(STATUS) == [
        "ePiframe v2.1.0",
        "  State:        Idle",
        "  Service:      Running",
        "  Next update:  at 15:20:10, in 10 mins 10 secs",
        "  Load:         0.50 0.25 0.12",
        "  Memory usage: 25%",
        "  Uptime:       up 1 day",
        "  Temperature:  48.3°C",
    ]


def test_status_lines_with_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "CONFIG_FILE", "/home/pi/ePiframe/config.cfg")
    status = Status(
        **{
            **STATUS.__dict__,
            "indexing": "12000 photos",
            "unclean": "Power cut or hang before 2026-12-04 15:14",
            "new_version": "v2.2.0",
            "new_version_url": "https://example.com/v2.2.0",
        }
    )

    lines = status_lines(status)

    assert lines[4:6] == [
        "  Indexing:     12000 photos",
        "  Last stop:    Power cut or hang before 2026-12-04 15:14",
    ]
    assert lines[-2] == "  Update:       v2.2.0 available"
    assert lines[-1].startswith("                -> Update: sudo ./install.sh --update")
    assert lines[-1].endswith("https://example.com/v2.2.0")


def test_status_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    write_config(tmp_path / "config.cfg")
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.cfg"))
    monkeypatch.setattr(paths, "PLUGINS_DIR", str(tmp_path / "plugins"))
    monkeypatch.setattr(system, "service_running", lambda: False)
    said: list[str] = []

    assert StatusConsole(said.append).run() == 0

    assert said[0] == f"ePiframe {VERSION}"
    assert "  Service:      Not running!" in said
    assert f"  Next update:  {UNKNOWN}" in said
    assert "  State:        Idle" in said


@pytest.mark.parametrize(("busy", "state"), [(True, "Busy"), (False, "Idle")])
def test_status_console_state_of_the_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, busy: bool, state: str
) -> None:
    monkeypatch.chdir(tmp_path)
    write_config(tmp_path / "config.cfg")
    monkeypatch.setattr(paths, "CONFIG_FILE", str(tmp_path / "config.cfg"))
    monkeypatch.setattr(paths, "PLUGINS_DIR", str(tmp_path / "plugins"))
    folder = Path(paths.STATUS_FILE).parent
    folder.mkdir(exist_ok=True)
    Path(paths.STATUS_FILE).write_text(json.dumps({"next_update": None, "busy": busy}))
    said: list[str] = []

    StatusConsole(said.append).run()

    # the service changes the photo: the busy state is in its memory, not a file
    assert f"  State:        {state}" in said
