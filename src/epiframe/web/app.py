"""The WebUI and REST API server of the frame (a thread of the service)."""

import dataclasses
import logging
import os
import socket
from collections.abc import Callable, Iterable
from functools import partial
from http import HTTPStatus
from typing import Any

from flask import Flask, render_template, request
from flask_login import LoginManager
from flask_wtf.csrf import generate_csrf
from werkzeug.exceptions import HTTPException
from werkzeug.serving import BaseWSGIServer, make_server

from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.core.audit import audit
from epiframe.core.first_setup import FirstSetup
from epiframe.core.logs import get_logger
from epiframe.plugins.base import Plugin
from epiframe.service.frame import Frame, Request
from epiframe.users.store import Users
from epiframe.version import VERSION
from epiframe.web import (
    assets,
    auth,
    backup_page,
    csrf,
    display_page,
    fragments,
    installer_page,
    oauth_page,
    pages,
    preview_page,
    setup_page,
    tiles_page,
    update_page,
    users_page,
)
from epiframe.web.actor import who
from epiframe.web.api import (
    API_PREFIX,
    LevelForbidden,
    allowed,
    declaration,
    error_response,
    level_required,
    user_level,
)
from epiframe.web.context import WebContext
from epiframe.web.drive_setup import DriveSetup, create_blueprint
from epiframe.web.endpoints import ROUTES
from epiframe.web.extensions import Level, MenuEntry, Route, Website
from epiframe.web.https import TlsServer, WsgiApp, redirect_app
from epiframe.web.secret import secret_key

log = get_logger("web")

MENU = (
    MenuEntry("Home", "/", "home-menu", "bi bi-house"),
    MenuEntry("Logs", "/logs", "logs-menu", "bi bi-activity", Level.ADMIN),
    MenuEntry("Stats", "/stats", "stats-menu", "bi bi-graph-up"),
    MenuEntry("Settings", "/settings", "settings-menu", "bi bi-gear", Level.ADMIN),
    MenuEntry("Tools", "/tools", "tools-menu", "bi bi-tools", Level.CONTROL),
    MenuEntry(
        "Diagnostics",
        "/diagnostics",
        "diagnostics-menu",
        "bi bi-clipboard-check",
        Level.ADMIN,
    ),
    MenuEntry("Plugins", "/plugins", "plugins-menu", "bi bi-plug", Level.ADMIN),
)
STATS_MENU = "/stats"


def _login_check(level: Level) -> Any:
    """The login check of ``level_required`` for a Blueprint's ``before_request``:
    ``None`` for a logged-in user with ``level`` (or without users), else the
    login page or ``403``."""
    return level_required(level)(lambda: None)()


def _drive_report(text: str) -> None:
    """The changes of the Google Drive setup page, with who made them."""
    audit(who(), f"Google Drive setup: {text}")


def api_http_error(error: HTTPException) -> Any:
    """``404``, ``405``… of the REST API as ``{"error": ...}`` (pages: HTML; a
    page the user's level doesn't allow: the no-access page in the WebUI frame)."""
    if request.path.startswith(API_PREFIX):
        return error_response(error.name, error.code or 500)
    if isinstance(error, LevelForbidden):
        page = render_template(
            "forbidden.html", needed=error.level, level=user_level(), levels=list(Level)
        )
        return page, HTTPStatus.FORBIDDEN
    return error


class WebUI:
    """The Flask app of ``frame`` (pages, REST API, plugin extensions)."""

    def __init__(
        self,
        frame: Frame,
        users: Users | None = None,
        secret_file: str | os.PathLike[str] | None = None,
    ) -> None:
        self.context = WebContext(frame, users or Users(paths.USERS_DB_FILE))
        self.context.menu.extend(MENU)
        # templates/ and static/ of the ePiframe directory
        self.app = Flask(__name__, root_path=str(frame.root))
        self.app.config.update(
            SECRET_KEY=secret_key(secret_file or paths.SECRET_KEY_FILE),
            # cross-site requests don't send the session cookie (POST forms)
            SESSION_COOKIE_SAMESITE="Lax",
            # over HTTPS the cookies of the login never go over plain HTTP
            SESSION_COOKIE_SECURE=self.https,
            REMEMBER_COOKIE_SECURE=self.https,
            # the token of the settings forms is valid as long as the session
            WTF_CSRF_TIME_LIMIT=None,
        )
        # the login is needed when there are users: checked for every request,
        # so a user added while the WebUI runs counts at once (False: tests set
        # LOGIN_DISABLED themselves)
        self.login_from_users = True
        self.context.install(self.app)
        assets.install(self.app)  # the change time in the static addresses
        self._login()
        pages.register(self.app)
        fragments.register(self.app)
        tiles_page.register(self.app)
        preview_page.register(self.app)
        display_page.register(self.app)
        backup_page.register(self.app)
        setup_page.register(self.app)
        users_page.register(self.app)
        update_page.register(self.app)
        oauth_page.register(self.app)
        installer_page.register(self.app)
        self._drive_setup()
        for route in ROUTES:
            self.add_route(route)
        self._extend()
        self.app.context_processor(self.template_context)
        # the plugin pages: the changes waiting for a restart
        self.app.jinja_env.globals["plugin_changes"] = self._plugin_changes
        self.app.register_error_handler(HTTPException, api_http_error)

    @property
    def frame(self) -> Frame:
        return self.context.frame

    @property
    def users(self) -> Users:
        return self.context.users

    def _login(self) -> None:
        manager = LoginManager()
        manager.init_app(self.app)
        manager.login_view = "login"
        manager.user_loader(auth.user_from_session)
        manager.request_loader(auth.user_from_request)
        manager.unauthorized_handler(auth.unauthorized)
        self.app.before_request(self._login_needed)
        self.app.before_request(csrf.protect)
        self.app.jinja_env.globals["csrf_token"] = generate_csrf

    def _login_needed(self) -> None:
        if self.login_from_users and request.endpoint != "static":
            self.app.config["LOGIN_DISABLED"] = not self.users.login_needed()

    def _drive_setup(self) -> None:
        DriveSetup(self._config, report=_drive_report).install(self.app)
        self.app.register_blueprint(
            create_blueprint(partial(_login_check, Level.ADMIN))
        )

    def _plugin_changes(self) -> list[str]:
        return self.frame.plugins.waiting()

    def _config(self) -> ConfigBase:
        self.frame.refresh()
        return self.frame.config

    # ------------------------------------------------------------- extensions

    def add_route(self, route: Route) -> None:
        self.app.add_url_rule(
            route.rule, view_func=route.view, methods=list(route.methods)
        )

    def add_menu_entries(self, entries: Iterable[MenuEntry]) -> None:
        self.context.menu.extend(entries)

    def _extend(self) -> None:
        plugins = self.frame.plugins
        for plugin in plugins.with_hook("extend_api"):
            self._plugin_hook(plugin, self._plugin_routes)
        # the plugins' actions are commands of the frame (Frame.commands)
        for plugin in plugins.with_hook("add_website"):
            self._plugin_hook(plugin, self._plugin_websites)

    @staticmethod
    def _plugin_hook(plugin: Plugin, extend: Any) -> None:
        try:
            extend(plugin)
        except Exception:  # a broken plugin must not stop the WebUI
            log.exception("Plugin %s failed to extend the WebUI", plugin.name)

    def _plugin_routes(self, plugin: Plugin) -> None:
        for route in plugin.extend_api(self.frame):
            # the endpoint is the name of the view (url_for in plugin pages); a
            # name ePiframe already uses stops the plugin's hook with an error
            if route.rule.startswith(API_PREFIX) and declaration(route.view):
                self.add_route(route)
            else:
                log.error(
                    "Plugin %s: %s skipped (must be under %s and declared with @api)",
                    plugin.name,
                    route.rule,
                    API_PREFIX,
                )

    def _plugin_websites(self, plugin: Plugin) -> None:
        for website in plugin.add_website(self.frame):
            if not isinstance(website, Website):
                raise TypeError(
                    "add_website must return epiframe.web.extensions.Website"
                    " objects (Plugin API v2)"
                )
            website.blueprint.before_request(partial(_login_check, website.level))
            self.app.register_blueprint(website.blueprint)
            # an entry is shown to the users who may open the pages
            self.add_menu_entries(
                dataclasses.replace(entry, level=max(entry.level, website.level))
                for entry in website.menu
            )

    # ---------------------------------------------------------------- serving

    def _menu(self) -> list[MenuEntry]:
        """The menu entries of the user's level (Stats only with ``show_stats``)."""
        stats = bool(self.frame.config.getint("show_stats"))
        return [
            entry
            for entry in self.context.menu
            if allowed(entry.level) and (stats or entry.url != STATS_MENU)
        ]

    def template_context(self) -> dict[str, Any]:
        config = self.frame.config
        return {
            "dark_theme": bool(config.getint("dark_theme")),
            "menu": self._menu(),
            "version": VERSION,
            "can_control": allowed(Level.CONTROL),  # the home page's controls
            "is_admin": allowed(Level.ADMIN),
            "home_assistant": self._home_assistant(),
            # the banner of every page: go on with the first-run setup
            "setup_pending": FirstSetup().pending and allowed(Level.ADMIN),
        }

    def _home_assistant(self) -> str:
        """The link to Home Assistant in the menu (empty: none), when the frame
        is shown there."""
        config = self.frame.config
        if not config.getint("use_mqtt"):
            return ""
        return config.get("home_assistant_url")

    @property
    def https(self) -> bool:
        """Whether the WebUI is served over HTTPS (``web_https``)."""
        config = self.frame.config
        return bool(config.getint("use_web") and config.getint("web_https"))

    def server(
        self, host: str | None = None, port: int | None = None
    ) -> BaseWSGIServer:
        """A server of the WebUI over HTTP bound to ``host``/``port`` (they
        replace the configured ones).

        Raises ``OSError`` if the address can't be used (werkzeug would call
        ``sys.exit``, which silently ends the service's WebUI thread).
        """
        host = host or self.frame.config.get("web_host")
        port = self.frame.config.getint("web_port") if port is None else port
        return _bound(host, port, lambda fd: _plain(host, port, self.app, fd))

    def servers(self) -> list[BaseWSGIServer]:
        """The servers of the service: the WebUI over HTTP, or over HTTPS with the
        HTTP port redirecting to it. Raises ``OSError`` like :meth:`server` and
        when the certificate can't be used."""
        if not self.https:
            return [self.server()]
        # loaded only when it is used (cryptography takes memory of a Pi Zero)
        from epiframe.core import certificate  # noqa: PLC0415

        config = self.frame.config
        host, port = config.get("web_host"), config.getint("web_https_port")
        tls = certificate.server_context(config)
        secure = _bound(host, port, lambda fd: TlsServer(host, port, self.app, tls, fd))
        redirect = redirect_app(port)
        plain = config.getint("web_port")
        return [
            secure,
            _bound(host, plain, lambda fd: _plain(host, plain, redirect, fd)),
        ]

    def start(self, host: str | None = None, port: int | None = None) -> None:
        """Serve until Ctrl+C (see :meth:`server`)."""
        self.server(host, port).serve_forever()


def _plain(host: str, port: int, app: WsgiApp, fd: int) -> BaseWSGIServer:
    return make_server(host, port, app, threaded=True, fd=fd)


def _bound(
    host: str, port: int, make: Callable[[int], BaseWSGIServer]
) -> BaseWSGIServer:
    """The server ``make`` gives for a socket bound to ``host``/``port``."""
    logging.getLogger("werkzeug").setLevel(logging.CRITICAL)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.create_server((host, port), family=family) as listening:
        # werkzeug serves a duplicate of the bound socket
        return make(listening.fileno())


def serve_test(host: str, port: int) -> None:
    """The WebUI of ``epiframe test-web``: the frame of the config, no service."""

    def on_trigger(trigger: Request) -> None:
        log.warning("%s requested: only the ePiframe service changes photos", trigger)

    WebUI(Frame(on_trigger, paths.CONFIG_FILE)).start(host, port)
