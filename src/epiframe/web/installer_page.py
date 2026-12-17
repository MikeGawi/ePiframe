"""The *Install* page of the plugins: the plugin catalog
(:mod:`epiframe.plugins.catalog`) with install, update and remove buttons
(:mod:`epiframe.plugins.installer`).

The list is searched and filtered in the browser (``static/js/plugin_install.js``,
the data of each plugin in the attributes of :class:`Row`), like the catalog site.

The running service loads the change after a restart: the plugin pages show the
changed folders with a *Restart now* button (``templates/_restart_waiting.html``,
``static/js/restart_waiting.js``). The Python packages of a plugin are installed
by the installer of ePiframe (the page shows the command).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flask import Flask, abort, flash, redirect, render_template, request, url_for

from epiframe.core.audit import audit
from epiframe.core.releases import deb_installed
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
)
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

admin_required = level_required(Level.ADMIN)
NAME = "name"  # the field with the folder name of the plugin
RESTART = "Restart the service to load the change (Restart now)."
DEB_PACKAGES = "sudo dpkg-reconfigure epiframe"
PACKAGES = "sudo ./install.sh --plugins (in the ePiframe folder)"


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


def packages_command() -> str:
    """The command that installs the Python packages of the plugins."""
    return DEB_PACKAGES if deb_installed() else PACKAGES


def _installed(result: Result, entry: Entry) -> None:
    context().frame.plugins.mark_changed(entry.name)
    done = "updated" if result.updated else "installed"
    audit(who(), f"plugin {entry.name} {done} ({result.commit})")
    flash(f"{entry.name} {done}. {RESTART}", "success")
    if result.requirements:
        flash(
            f"{entry.name} needs Python packages ({REQUIREMENTS}): run"
            f" {packages_command()} on the frame before the restart.",
            "warning",
        )


def _removed(name: str) -> None:
    context().frame.plugins.mark_changed(name)
    audit(who(), f"plugin {name} removed")
    flash(f"{name} removed. {RESTART}", "success")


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
