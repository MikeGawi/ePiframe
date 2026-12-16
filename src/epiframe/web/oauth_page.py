"""The *Login* page of a plugin with an OAuth 2 login (:mod:`epiframe.plugins.oauth`).

1. *Open the login page*: a new tab with the login page of the service (a new
   ``state`` and PKCE verifier each time);
2. the user pastes the address the browser went to after the login (it doesn't
   open: ``redirect_uri`` is on the computer of the user) and *Log in* gets the
   tokens;
3. *Log out* forgets them.
"""

from typing import Any

from flask import Flask, abort, flash, redirect, render_template, request, url_for

from epiframe.core.audit import audit
from epiframe.plugins.base import Plugin
from epiframe.plugins.oauth import LoginError, OAuthLogin
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

admin_required = level_required(Level.ADMIN)
ADDRESS = "address"  # the field with the pasted address
LONGEST_ADDRESS = 4000


def login_of(plugin: Plugin) -> OAuthLogin | None:
    """The login of ``plugin`` (``None``: it has none now or it failed)."""
    try:
        return plugin.oauth_login()
    except Exception as error:
        plugin.logger.error(f"No login: {error!r}")
        return None


def _found(folder: str) -> tuple[Plugin, OAuthLogin | None]:
    frame = context().frame
    frame.refresh()
    for plugin in frame.plugins.plugins:
        if plugin.folder == folder and plugin.implements("oauth_login"):
            return plugin, login_of(plugin)
    abort(404)


def _act(plugin: Plugin, login: OAuthLogin) -> Any:
    """The button pressed: open the login page, finish it or log out."""
    action = request.form.get(ACTION)
    name = login.provider.name
    if action == "start":
        return redirect(login.start())
    if action == "logout":
        login.logout()
        audit(who(), f"plugin {plugin.name} logged out of {name}")
        flash(f"Logged out of {name}.", "success")
    elif action == "finish":
        _finish(plugin, login)
    return redirect(url_for("plugin_login", folder=plugin.folder))


def _finish(plugin: Plugin, login: OAuthLogin) -> None:
    """Get the tokens with the pasted address."""
    name = login.provider.name
    try:
        login.finish(request.form.get(ADDRESS, "")[:LONGEST_ADDRESS])
    except LoginError as error:
        flash(str(error))
        return
    audit(who(), f"plugin {plugin.name} logged in to {name}")
    plugin.report_success()
    flash(f"Logged in to {name}.", "success")


@admin_required
def plugin_login(folder: str) -> Any:
    plugin, login = _found(folder)
    if request.method == "POST":
        check_csrf()
        if login is None:
            abort(409)
        return _act(plugin, login)
    return render_template(
        "plugins.html",
        not_loaded=context().frame.plugins.not_loaded,
        plugins=context().frame.plugins.plugins,
        plugin=plugin,
        sections=plugin.config.get_sections(),
        section=None,
        login_page=True,
        login=login,
    )


def register(app: Flask) -> None:
    app.add_url_rule(
        "/plugins/<folder>/oauth/login",
        view_func=plugin_login,
        methods=("GET", "POST"),
    )
