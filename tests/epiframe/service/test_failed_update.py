import json
import logging
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.service import failed_update
from epiframe.service.failed_update import FailedUpdate


def write(content: str) -> Path:
    path = Path(paths.FAILED_UPDATE_FILE)
    path.write_text(content)
    return path


def test_taken_once() -> None:
    path = write(json.dumps({"failed": "v2.6.0", "version": "v2.5.0", "log": "/x"}))

    found = failed_update.take()

    assert found == FailedUpdate("v2.6.0", "v2.5.0", "/x")
    assert not path.exists()
    assert failed_update.take() is None
    assert found.sentence() == (
        "The update to ePiframe v2.6.0 failed, v2.5.0 runs again with the settings"
        " of before the update (log: /x)."
    )


@pytest.mark.parametrize("content", ["{", "[1]", "{}"])
def test_damaged_file(content: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="epiframe")
    path = write(content)

    assert failed_update.take() == FailedUpdate("?", "?", "?")
    assert not path.exists()
    assert ("Can't read" in caplog.text) is (content == "{")
