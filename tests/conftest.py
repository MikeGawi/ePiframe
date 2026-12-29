import glob
import os
import shutil

import pytest
import requests_mock

from epiframe.config import paths
from tests.helpers.helpers import remove_file
from tests.helpers.plugins import ORDER_FILE

pytest_plugins = ["pytester"]  # tests of epiframe.plugins.testing


@pytest.fixture(scope="module")
def requests_mocker():
    with requests_mock.mock(real_http=True) as mocker:
        yield mocker


@pytest.fixture(scope="session")
def display_folder(tmp_path_factory):
    return tmp_path_factory.mktemp("display")


@pytest.fixture(autouse=True)
def display_files(display_folder, monkeypatch):
    """Tests that show photos use display files of their own (not ``misc/``).

    Per test: ``test_paths.py`` reloads ``paths`` (back to the real values).
    """
    monkeypatch.setattr(
        paths, "DISPLAY_LOCK_FILE", str(display_folder / "display.lock")
    )
    monkeypatch.setattr(
        paths, "DISPLAY_STATE_FILE", str(display_folder / "display.json")
    )
    (display_folder / "display.json").unlink(missing_ok=True)  # of another test
    return display_folder


@pytest.fixture(autouse=True)
def service_files(tmp_path, monkeypatch):
    """The last photo change, the temporary content, the uploads, the marker, the unclean stop record, the release check of the service in
    the test folder (not ``misc/``), and its published status (no folder: not
    written)."""
    monkeypatch.setattr(paths, "SCHEDULE_FILE", str(tmp_path / "schedule.json"))
    monkeypatch.setattr(paths, "TEMPORARY_FILE", str(tmp_path / "temporary.json"))
    monkeypatch.setattr(paths, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(
        paths, "PLUGIN_PROBLEMS_FILE", str(tmp_path / "plugin_problems.json")
    )
    monkeypatch.setattr(
        paths, "PLUGIN_CATALOG_FILE", str(tmp_path / "plugin_catalog.json")
    )
    monkeypatch.setattr(paths, "SERVICE_MARKER_FILE", str(tmp_path / "service.running"))
    monkeypatch.setattr(paths, "UNCLEAN_FILE", str(tmp_path / "unclean.json"))
    monkeypatch.setattr(
        paths, "FAILED_UPDATE_FILE", str(tmp_path / "update-failed.json")
    )
    monkeypatch.setattr(
        paths, "UPDATE_STARTED_FILE", str(tmp_path / "update-started.json")
    )
    monkeypatch.setattr(
        paths, "WEB_CERTIFICATE_FILE", str(tmp_path / "web-certificate.pem")
    )
    monkeypatch.setattr(paths, "WEB_KEY_FILE", str(tmp_path / "web-certificate.key"))
    monkeypatch.setattr(paths, "NOTIFY_FILE", str(tmp_path / "notify.json"))
    monkeypatch.setattr(paths, "RELEASE_FILE", str(tmp_path / "release.json"))
    monkeypatch.setattr(paths, "STATUS_FILE", str(tmp_path / "run" / "status.json"))


@pytest.fixture(scope="session", autouse=True)
def cleanup(request):
    def clean():
        files = glob.glob("test_log.log.*.gz")
        files.extend(glob.glob("logs/ePiframe.log.*.gz"))
        for file in files:
            os.remove(file)
        if os.path.exists("PATH"):
            shutil.rmtree("PATH")
        remove_file("log.test")
        remove_file("test_users.db")
        remove_file(ORDER_FILE)

    request.addfinalizer(clean)


def pytest_collection_modifyitems(session, config, items: list):
    first = get_first(items)
    items[:] = [item for item in items if item not in first]
    [items.insert(0, item) for item in first]


def get_first(items):
    first = [
        item
        for item in items
        if item.name
        in [
            "test_fixture_request_mocker",
        ]
    ]
    return first
