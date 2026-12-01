import json
from pathlib import Path

import pytest

from epiframe.version import VERSION
from scripts import openapi


def test_core_document() -> None:
    result = openapi.core_document()

    assert result["info"]["version"] == VERSION
    assert "/api/get_status" in result["paths"]
    assert "/api/openapi.json" in result["paths"]


def test_main_writes_the_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "dist" / "openapi.json"

    assert openapi.main([str(output)]) == 0

    assert json.loads(output.read_text()) == openapi.core_document()
    assert output.read_text().endswith("}\n")
    assert capsys.readouterr().out == f"{output}\n"


def test_main_default_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    assert openapi.main([]) == 0

    assert json.loads((tmp_path / "openapi.json").read_text())["openapi"] == "3.1.0"
