"""The Home Assistant configuration in ``docs/API.md`` fits the API."""

import re
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from epiframe.service.frame import Frame
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import REPOSITORY

API_DOCS = REPOSITORY / "docs" / "API.md"
VALUES = {"times | default(2)": "2", "power": "on"}  # of the templates in addresses


def package() -> str:
    """The text of ``packages/epiframe.yaml``."""
    blocks = re.findall(r"```yaml\n(.*?)```", API_DOCS.read_text(), re.DOTALL)
    (found,) = [block for block in blocks if block.startswith("rest:")]
    return str(found)


def address(text: str) -> str:
    """``text`` with the values of its templates."""
    return re.sub(
        r"\{\{(.*?)\}\}",
        lambda found: VALUES.get(" ".join(found[1].split()), "2026-12-11"),
        text,
    )


def addresses() -> list[str]:
    joined = re.sub(r"\{\{\s+", "{{ ", package())  # folded lines
    path = r"http://192\.168\.0\.123(/api/(?:\{\{.*?\}\}|[^\s\"])*)"
    return [address(text) for text in re.findall(path, joined)]


@pytest.fixture
def client(web: WebUI, frame: Frame, tmp_path: Path) -> FlaskClient:
    frame.config.set("photo_convert_path", str(tmp_path))
    frame.path("photo_convert_filename").write_bytes(b"BM")
    return web.app.test_client()


def test_addresses(client: FlaskClient) -> None:
    found = addresses()

    assert len(found) == 7
    for path in found:
        if path == "/api/upload_photo":
            assert client.post(path).status_code == 400  # there, without a file
        else:
            assert client.get(path).status_code == 200, path


def test_values(client: FlaskClient) -> None:
    answered = {
        *(client.get("/api/get_status").json or {}),
        *(client.get("/api/display_power=").json or {}),
    }
    dotted = set(re.findall(r"value_json\.(\w+)", package()))
    indexed = set(re.findall(r"value_json\['(\w+)'\]", package()))

    assert dotted | indexed <= answered
    # value_json.update would be the method of the dictionary
    assert not [name for name in dotted if hasattr(dict, name)]
