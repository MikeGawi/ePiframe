import json
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.service import published
from epiframe.service.published import Published, publish, read_published

MOMENT = datetime(2026, 12, 5, 15, 20, 10).astimezone()


@pytest.fixture
def folder() -> Path:
    """The runtime folder of the service (systemd makes it)."""
    path = Path(paths.STATUS_FILE).parent
    path.mkdir()
    return path


@pytest.mark.usefixtures("folder")
@pytest.mark.parametrize("when", [MOMENT, None])
def test_publish(when: datetime | None) -> None:
    publish(when)

    assert read_published() == Published(when)


@pytest.mark.usefixtures("folder")
def test_publish_busy() -> None:
    publish(MOMENT, busy=True)

    assert read_published() == Published(MOMENT, busy=True)


@pytest.mark.usefixtures("folder")
def test_publish_on_hold() -> None:
    publish(None, held=True)

    assert read_published() == Published(None, held=True)


@pytest.mark.usefixtures("folder")
@pytest.mark.parametrize("busy", ['"yes"', "1", "null"])
def test_read_published_busy_only_true(busy: str) -> None:
    Path(paths.STATUS_FILE).write_text(f'{{"next_update": null, "busy": {busy}}}')

    assert read_published() == Published(None)


@pytest.mark.usefixtures("folder")
def test_read_published_of_an_older_service() -> None:
    Path(paths.STATUS_FILE).write_text('{"next_update": null}')

    assert read_published() == Published(None, busy=False)


def test_publish_without_the_folder() -> None:
    publish(MOMENT)

    assert not Path(paths.STATUS_FILE).exists()
    assert read_published() is None


def test_publish_failure_is_ignored(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write(path: object, text: str) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(published, "write_text_atomic", write)

    publish(MOMENT)

    assert read_published() is None


@pytest.mark.parametrize(
    "content", ["not json", "{}", json.dumps({"next_update": "soon"}), "[]"]
)
def test_read_published_invalid(folder: Path, content: str) -> None:
    Path(paths.STATUS_FILE).write_text(content)

    assert read_published() is None


def test_read_published_huge_time(folder: Path) -> None:
    Path(paths.STATUS_FILE).write_text(json.dumps({"next_update": 1e20}))

    assert read_published() is None
