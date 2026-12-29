import os
from pathlib import Path

import pytest
from flask import Flask, render_template_string

from epiframe.web import assets


@pytest.fixture
def app(tmp_path: Path) -> Flask:
    (tmp_path / "static" / "js").mkdir(parents=True)
    script = tmp_path / "static" / "js" / "page.js"
    script.write_text("")
    os.utime(script, (1_700_000_000.5, 1_700_000_000.5))
    made = Flask(__name__, root_path=str(tmp_path))
    assets.install(made)
    return made


def address(app: Flask, **values: object) -> str:
    with app.test_request_context():
        return render_template_string(
            "{{ url_for('static', **values) }}", values=values
        )


def test_the_change_time_in_the_address(app: Flask) -> None:
    assert address(app, filename="js/page.js") == "/static/js/page.js?v=1700000000"


def test_a_new_file_a_new_address(app: Flask) -> None:
    before = address(app, filename="js/page.js")
    script = Path(app.static_folder or "", "js", "page.js")
    os.utime(script, (1_800_000_000, 1_800_000_000))

    assert address(app, filename="js/page.js") != before


@pytest.mark.parametrize("filename", ["js/missing.js", "../secret.txt"])
def test_no_time_without_the_file(app: Flask, filename: str) -> None:
    assert "?v=" not in address(app, filename=filename)


def test_a_given_value_stays(app: Flask) -> None:
    assert address(app, filename="js/page.js", v="7").endswith("?v=7")


def test_other_addresses_unchanged(app: Flask) -> None:
    app.add_url_rule("/page", "page", lambda: "")

    with app.test_request_context():
        assert render_template_string("{{ url_for('page') }}") == "/page"


def test_no_static_folder() -> None:
    assert assets.change_time(None, "js/page.js") is None
