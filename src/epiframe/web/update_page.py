"""The update from the WebUI: the *Update Now* button of the Tools page with the
release notes, and what the page shows while the update runs
(``static/js/update.js`` asks :func:`update_state`; the service and the WebUI
are stopped for a while meanwhile)."""

from dataclasses import dataclass
from typing import Any

from flask import Flask, jsonify
from markupsafe import Markup

from epiframe.core import updater
from epiframe.core.releases import Release
from epiframe.service.commands import Command, Commands
from epiframe.version import VERSION
from epiframe.web.api import allowed, level_required
from epiframe.web.extensions import Level
from epiframe.web.notes import notes_html

UPDATE = "update"


@dataclass(frozen=True)
class UpdateSection:
    command: Command | None  # the button (admins of an installation with the unit)
    notes: Markup


def update_section(commands: Commands, release: Release | None) -> UpdateSection:
    command = commands.get(UPDATE)
    usable = command is not None and allowed(command.level) and command.available()
    notes = notes_html(release.notes) if release else Markup("")
    return UpdateSection(command if usable else None, notes)


@level_required(Level.ADMIN)
def update_state() -> Any:
    """Whether the update runs, the running version and the end of its log."""
    return jsonify(
        running=updater.in_progress() or updater.running(),
        version=VERSION,
        log=updater.log_tail(),
    )


def register(app: Flask) -> None:
    app.add_url_rule("/tools/update-state", view_func=update_state, methods=["GET"])
