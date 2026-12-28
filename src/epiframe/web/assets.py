"""The static files of the WebUI with their change time in the address.

``url_for("static", filename="js/epiframe.js")`` gives
``/static/js/epiframe.js?v=1767052800``: the number changes with the file (an
update, a new package, ``git pull`` on a branch), so the browser fetches a new
file at once and keeps an unchanged one in its cache, without the hard refresh
(Ctrl+Shift+R) after an update.
"""

from pathlib import Path
from typing import Any

from flask import Flask
from werkzeug.security import safe_join

STATIC = "static"  # the endpoint of the static files
PARAMETER = "v"


def change_time(folder: str | None, filename: str) -> int | None:
    """The change time of ``filename`` in ``folder`` in whole seconds
    (``None``: no such file)."""
    path = safe_join(folder, filename) if folder else None
    if path is None:
        return None
    try:
        return int(Path(path).stat().st_mtime)
    except OSError:
        return None


def install(app: Flask) -> None:
    """Every address of a static file of ``app`` gets its change time."""

    def add(endpoint: str, values: dict[str, Any]) -> None:
        if endpoint != STATIC or PARAMETER in values or "filename" not in values:
            return
        changed = change_time(app.static_folder, str(values["filename"]))
        if changed is not None:
            values[PARAMETER] = changed

    app.url_defaults(add)
