"""A configuration of a frame in ``tmp_path`` for the checks."""

from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.config.manager import ConfigManager


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)  # relative paths of the default config
    return ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)
