"""The *Install* page of the plugins: the plugin catalog
(:mod:`epiframe.plugins.catalog`) with install, update and remove buttons
(:mod:`epiframe.plugins.installer`).

The list is searched and filtered in the browser (``static/js/plugin_install.js``,
the data of each plugin in the attributes of :class:`Row`), like the catalog site.

The running service loads the change after a restart: the plugin pages show the
changed folders with a *Restart now* button (``templates/_restart_waiting.html``,
``static/js/restart_waiting.js``). After an install, an update or a removal the
page counts :data:`COUNTDOWN_SECONDS` down and restarts the service by itself
(2.7); *Later* stops the countdown, e.g. to install more plugins and restart
once, and so does leaving the page. The countdown is left out when a plugin
needs Python packages: they are installed by the installer of ePiframe first
(the page shows the command). The restart (:func:`plugin_restart`) waits for the
end of a photo change.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from epiframe.core.audit import audit
from epiframe.core.logs import get_logger
from epiframe.plugins.catalog import (
    CATALOG_SITE,
    Catalog,
    Entry,
    Service,
    read_catalog,
)
from epiframe.plugins.installer import (
    REQUIREMENTS,
    Installed,
    Installer,
    InstallError,
    Result,
    installed_plugin,
    packages_command,
)
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

if TYPE_CHECKING:
    from epiframe.service.frame import Frame

admin_required = level_required(Level.ADMIN)
NAME = "name"  # the field with the folder name of the plugin
RESTART = "Restart the service to load the change (Restart now)."
COUNTDOWN = "restart_countdown"  # in the session: the next page counts down
COUNTDOWN_SECONDS = 20
IDLE_WAIT = 120  # seconds the restart waits for the end of a photo change, at most

log = get_logger("web")


@dataclass(frozen=True)
class Row:
    """A plugin of the catalog and its folder on the frame (``None``: not
    installed); ``unsupported``: why it can't run on this ePiframe."""

    entry: Entry
    installed: Installed | None
    unsupported: str

    @property
    def search(self) -> str:
        """The text the search looks in (lower case)."""
        entry = self.entry
        services = [service.name for service in entry.services]
        words = [entry.name, entry.author, entry.description, *entry.types, *services]
        return " ".join(words).lower()

    @property
    def services(self) -> str:
        """The choices of the services filter it matches: ``none`` (no
        services), ``free`` (none paid or with a key), ``key``, ``paid``."""
        services = self.entry.services
        key, paid = _needs(services)
        kinds = {"none": not services, "free": not (key or paid), "key": key}
        return " ".join(
            kind for kind, wanted in (kinds | {"paid": paid}).items() if wanted
        )


def _needs(services: tuple[Service, ...]) -> tuple[bool, bool]:
    """Whether any of ``services`` needs a key (or an account), is paid."""
    return any(one.key for one in services), any(one.paid for one in services)


def rows(catalog: Catalog, directory: Path) -> list[Row]:
    return [
        Row(entry, installed_plugin(directory, entry.name), entry.unsupported())
        for entry in catalog.entries
    ]


def types(catalog: Catalog) -> list[str]:
    """The types of the plugins of ``catalog`` (the type filter)."""
    return sorted({kind for entry in catalog.entries for kind in entry.types})


def _installed(result: Result, entry: Entry) -> None:
    context().frame.plugins.mark_changed(entry.name)
    done = "updated" if result.updated else "installed"
    audit(who(), f"plugin {entry.name} {done} ({result.commit})")
    if not result.requirements:
        _changed(f"{entry.name} {done}.")
        return
    flash(f"{entry.name} {done}. {RESTART}", "success")
    flash(
        f"{entry.name} needs Python packages ({REQUIREMENTS}): run"
        f" {packages_command()} on the frame before the restart.",
        "warning",
    )


def _removed(name: str) -> None:
    context().frame.plugins.mark_changed(name)
    audit(who(), f"plugin {name} removed")
    _changed(f"{name} removed.")


def _changed(message: str) -> None:
    """A change the service loads after a restart: the next page counts down."""
    flash(message, "success")
    session[COUNTDOWN] = True


def countdown() -> bool:
    """Whether this page counts down to the restart (once after a change)."""
    return bool(session.pop(COUNTDOWN, False))


def restart_when_idle(
    frame: "Frame", sleep: Callable[[float], None] = time.sleep
) -> None:
    """Restart the service once the photo change ends (:data:`IDLE_WAIT`
    seconds at most: a stuck change doesn't stop the restart)."""
    for _ in range(IDLE_WAIT):
        if not frame.busy:
            break
        sleep(1)
    frame.restart()


@admin_required
def plugin_restart() -> Any:
    """Restart the service to load the changed plugins (*Restart now* and the
    countdown): answered at once, the restart comes after the photo change."""
    check_csrf()
    frame = context().frame
    audit(who(), "service restart to load the plugins")
    if frame.busy:
        log.info("The restart waits for the end of the photo change")
    threading.Thread(
        target=restart_when_idle, args=(frame,), name="restart", daemon=True
    ).start()
    return "", HTTPStatus.ACCEPTED


def _act(directory: Path) -> None:
    """The button pressed: install (or update) or remove a catalog plugin."""
    action, name = request.form.get(ACTION), request.form.get(NAME, "")
    entry = read_catalog().find(name)
    if entry is None or action not in ("install", "remove"):
        abort(400)
    installer = Installer(directory)
    try:
        if action == "install":
            _installed(installer.install(entry), entry)
        else:
            installer.remove(entry.name)
            _removed(entry.name)
    except InstallError as error:
        flash(f"{name}: {error}")


@admin_required
def plugin_install() -> Any:
    manager = context().frame.plugins
    if request.method == "POST":
        check_csrf()
        _act(manager.directory)
        # the filters of the list (in the address) stay
        query = request.query_string.decode()
        return redirect(url_for("plugin_install") + (f"?{query}" if query else ""))
    catalog = read_catalog()
    return render_template(
        "plugins.html",
        not_loaded=manager.not_loaded,
        plugins=manager.plugins,
        install_page=True,
        catalog=catalog,
        rows=rows(catalog, manager.directory),
        types=types(catalog),
        directory=manager.directory,
        packages=packages_command(),
        site=CATALOG_SITE,
    )


def register(app: Flask) -> None:
    app.add_url_rule(
        "/plugins/install", view_func=plugin_install, methods=("GET", "POST")
    )
    app.add_url_rule("/plugins/restart", view_func=plugin_restart, methods=("POST",))
    app.jinja_env.globals["restart_countdown"] = countdown
    app.jinja_env.globals["countdown_seconds"] = COUNTDOWN_SECONDS
