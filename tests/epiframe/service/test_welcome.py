from datetime import datetime
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.core.first_setup import FirstSetup
from epiframe.display import welcome as display_welcome
from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.service import welcome as welcome_module
from epiframe.service.frame import Trigger
from epiframe.service.scheduler import PhotoScheduler
from epiframe.service.welcome import WelcomeScreen, photo_count
from tests.epiframe.service.conftest import MakeFrame
from tests.epiframe.service.test_scheduler import ALWAYS, Starts

WELCOME, PHOTO = Trigger.WELCOME.arguments, Trigger.NEXT_PHOTO.arguments


@pytest.fixture(autouse=True)
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(paths, "SETUP_FILE", str(tmp_path / "setup.pending"))
    monkeypatch.setattr(paths, "WELCOME_FILE", str(tmp_path / "data/welcome.json"))


class Photos(Starts):
    """No photos: only the welcome screen can be shown."""

    works = True

    def __call__(self, arguments: tuple[str, ...]) -> bool:  # type: ignore[override]
        super().__call__(arguments)
        return self.works and tuple(arguments) == WELCOME


def scheduler(make_frame: MakeFrame, starts: Starts, web: str = "1") -> PhotoScheduler:
    frame = make_frame(use_web=web, **ALWAYS)
    return PhotoScheduler(frame, starts, lambda _: False)


def add_photo() -> None:
    with PhotoIndex("photos.db") as index:
        index.replace_source("local", [Photo("a.jpg", "local", datetime(2026, 1, 1))])


def test_first_picture_of_a_new_frame(make_frame: MakeFrame) -> None:
    FirstSetup().path.touch()
    starts = Starts()
    service = scheduler(make_frame, starts)
    service.task()
    assert starts == [WELCOME]
    assert Path(paths.WELCOME_FILE).is_file()
    assert service.due(service.frame.next_update) is Trigger.NEXT_PHOTO  # type: ignore[arg-type]
    service.change(Trigger.NEXT_PHOTO)
    assert starts == [WELCOME, PHOTO]
    assert not Path(paths.WELCOME_FILE).exists()


@pytest.mark.parametrize(("web", "pending"), [("0", True), ("1", False)])
def test_photo_first(make_frame: MakeFrame, web: str, pending: bool) -> None:
    if pending:
        FirstSetup().path.touch()
    starts = Starts()
    scheduler(make_frame, starts, web).task()
    assert starts == [PHOTO]


def test_no_photos(make_frame: MakeFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    starts = Photos()
    service = scheduler(make_frame, starts, web="0")
    service.change(Trigger.NEXT_PHOTO)
    assert starts == [PHOTO, WELCOME]
    assert service.frame.timetable.changed is not None
    # on the display already
    service.change(Trigger.NEXT_PHOTO)
    assert starts[2:] == [PHOTO]
    # it has something new to say
    monkeypatch.setattr(display_welcome, "WEB_OFF", "other")
    service.change(Trigger.NEXT_PHOTO)
    assert starts[3:] == [PHOTO, WELCOME]


def test_display_that_does_not_work(make_frame: MakeFrame) -> None:
    starts = Photos()
    starts.works = False
    service = scheduler(make_frame, starts)
    service.change(Trigger.NEXT_PHOTO)
    assert starts == [PHOTO, WELCOME]
    assert service.frame.timetable.changed is None
    assert not Path(paths.WELCOME_FILE).exists()


def test_photo_on_the_display_stays(make_frame: MakeFrame) -> None:
    starts = Starts()
    service = scheduler(make_frame, starts)
    service.change(Trigger.NEXT_PHOTO)
    starts.shown = False
    service.change(Trigger.NEXT_PHOTO)
    assert starts == [PHOTO, PHOTO]


def test_other_errors(make_frame: MakeFrame) -> None:
    service = scheduler(make_frame, Starts())
    assert photo_count(service.frame) == 0
    assert service.welcome.instead
    add_photo()
    assert photo_count(service.frame) == 1
    assert not service.welcome.instead


def test_read_only_folder(
    make_frame: MakeFrame,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(*_: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(welcome_module, "write_text_atomic", refuse)
    WelcomeScreen(make_frame()).shown(True)
    assert "read-only" in caplog.text
