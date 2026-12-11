"""A frame in ``tmp_path``."""

from unittest.mock import MagicMock

import pytest

# fixtures used by the tests of this directory
from tests.epiframe.service.conftest import (  # noqa: F401
    make_frame,
    plugins,
    triggers,
)


@pytest.fixture(autouse=True)
def no_plugins(plugins: MagicMock) -> None:  # noqa: F811
    plugins.return_value.with_hook.return_value = []
