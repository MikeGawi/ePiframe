"""The WebUI pages (server-rendered on templates/base.html)."""

import os
import tempfile
from dataclasses import dataclass
from typing import Any

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import login_user, logout_user

from epiframe.config import manager as config_manager
from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.config.property import ConfigError
from epiframe.core.audit import audit
from epiframe.core.first_setup import FirstSetup
from epiframe.core.releases import deb_installed, install_url
from epiframe.plugins.base import Plugin
from epiframe.plugins.cadence import CADENCE_SECTION, CadenceConfig, cadence_file
from epiframe.plugins.manager import PluginManager
from epiframe.processing.orientation import SAFE_MARGIN_ENTRIES
from epiframe.service.commands import Command, Commands
from epiframe.service.frame import Frame
from epiframe.service.upload_commands import upload_answer
from epiframe.stats.metrics import GROUPS
from epiframe.stats.store import Period
from epiframe.users.store import UserError
from epiframe.version import VERSION
from epiframe.web.actor import address, who
from epiframe.web.api import ApiError, allowed, level_required, login_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf, token_valid
from epiframe.web.display_page import display_name
from epiframe.web.endpoints import save_upload, upload_options
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION, apply_form, reset_needed, settings_form
from epiframe.web.status import new_version
from epiframe.web.update_page import update_section

PLUGINS_SITE = "https://github.com/MikeGawi/ePiframe_plugin"
# the API docs page loads fonts and data only from the frame
API_DOCS_POLICY = "font-src 'self'; connect-src 'self'"
GET_POST = ("GET", "POST")
POWER_OFF = ("poweroff", "storage")  # the commands that power off the frame
DRIVE_SECTION = "Sources"  # its page links to the Google Drive setup
SAVE = "save"  # the action of the Save button of a settings form
admin_required = level_required(Level.ADMIN)
control_required = level_required(Level.CONTROL)
# the names of the periods on the stats page
PERIOD_LABELS = {
    Period.DAY: "24 h",
    Period.WEEK: "Week",
    Period.MONTH: "Month",
    Period.YEAR: "Year",
}

# ------------------------------------------------------------------ login/logout


def login() -> Any:
    if request.method == "GET":
        return render_template("login.html")
    if not token_valid():  # e.g. the page was left open past the session
        flash("The page has expired, please log in again.")
        return redirect(url_for("login"))
    username = request.form.get("username")
    if not username:
        flash("Please fill in all required data!")
        return redirect("/")
    try:
        user = context().users.authenticate(username, request.form.get("password", ""))
    except UserError:
        audit(f"WebUI ({address()})", f"failed login as {username!r}", warning=True)
        flash("Please check your login details and try again!")
        return redirect("/")
    login_user(user, remember=bool(request.form.get("remember")))
    audit(who(), f"logged in ({user.level.text})")
    return redirect("/")


@login_required
def logout() -> Any:
    audit(who(), "logged out")
    logout_user()
    return redirect("/")


# ---------------------------------------------------------------- simple pages


@login_required
def index() -> Any:
    if FirstSetup().pending and allowed(Level.ADMIN):  # a new frame
        return redirect(url_for("setup"))
    return render_template("index.html", version=VERSION)


def allowed_buttons(commands: Commands) -> list[Command]:
    """The commands with a button that the user may run."""
    return [command for command in commands.buttons() if allowed(command.level)]


def tool_buttons(commands: Commands) -> tuple[list[Command], list[Command]]:
    """The buttons of the Tools page the user may run: the list and those that
    power off (the page shows them apart from the others)."""
    buttons = allowed_buttons(commands)
    power_off = [command for command in buttons if command.name in POWER_OFF]
    return [command for command in buttons if _in_tools(command)], power_off


def _in_tools(command: Command) -> bool:
    return command.button is not None and command.button.tools


@control_required
def tools() -> Any:
    ctx = context()
    listed, power_off = tool_buttons(ctx.frame.commands)
    release = new_version(ctx.frame)
    deb = deb_installed()
    return render_template(
        "tools.html",
        commands=listed,
        power_off=power_off,
        release=release,
        update=update_section(ctx.frame.commands, release),
        version=VERSION,
        steps=install_url(deb),
        deb=deb,
        admin=allowed(Level.ADMIN),
    )


@admin_required
def logs() -> Any:
    return render_template("logs.html")


@admin_required
def diagnostics_page() -> Any:
    return render_template("diagnostics.html")


def _api_docs_page(template: str) -> Any:
    open_api = bool(current_app.config.get("LOGIN_DISABLED"))  # no users: no key
    page = render_template(template, spec=url_for("openapi"), open_api=open_api)
    response = make_response(page)
    # RapiDoc refers to fonts on fonts.gstatic.com: the page uses only its own
    response.headers["Content-Security-Policy"] = API_DOCS_POLICY
    return response


@login_required
def api_docs() -> Any:
    """The REST API described by ``/api/openapi.json`` (RapiDoc) in the WebUI,
    "Try" uses the login of the user."""
    return _api_docs_page("api_docs.html")


def api_docs_public() -> Any:
    """The same documentation on its own page without the menu, public like the
    document; "Try" uses the login, if there is one, else it needs an API key."""
    return _api_docs_page("api_docs_public.html")


@login_required
def stats() -> Any:
    # the value of a choice: its metrics, as the endpoint takes them
    groups = {",".join(metrics): name for name, metrics in GROUPS.items()}
    return render_template(
        "stats.html", version=VERSION, groups=groups, periods=PERIOD_LABELS
    )


@control_required
def upload_photo_page() -> Any:
    """The upload form of the home page (the REST API answers JSON instead)."""
    check_csrf()
    try:
        flash(_upload(context().frame), "success")
    except ApiError as error:
        flash(error.message)
    return redirect("/")


def _upload(frame: Frame) -> str:
    """Put the photos of the form into the queue; the answer to show."""
    files = [file for file in request.files.getlist("file") if file.filename]
    if not files:
        raise ApiError("No file!")
    options = upload_options(
        request.form.get("time", ""),
        request.form.get("keep") == "1",
        request.form.get("caption", ""),
    )
    return upload_answer(frame, save_upload(frame, files, options), options)


# -------------------------------------------------------------------- settings


def apply_settings(config: ConfigBase, names: list[str], what: str) -> None:
    """Do what the button of a settings form says; a save is logged with who."""
    apply_form(config, names, request.form)
    if request.form.get(ACTION) == SAVE and not config.unsaved:
        audit(who(), f"{what} saved")


@admin_required
def settings_home() -> Any:
    frame = context().frame
    frame.refresh()
    return redirect(url_for("settings", section=frame.config.get_sections()[0]))


@admin_required
def settings(section: str) -> Any:
    config = context().frame.config
    if section not in config.get_sections():
        abort(404)
    names = config.get_section_properties(section)
    if request.method == "POST":
        check_csrf()
        apply_settings(config, names, f"settings of {section}")
        return redirect(request.path)
    return render_template(
        "settings.html",
        form=settings_form(config, names),
        drive_setup=section == DRIVE_SECTION,
        display_setup=section == "Display",
        display=display_name(config) if section == "Display" else "",
        section=section,
        sections=config.get_sections(),
        reset_needed=reset_needed(config, names),
        unsaved=config.unsaved,
        version=VERSION,
    )


CALIBRATION_NAMES = (*SAFE_MARGIN_ENTRIES, "safe_margin_image")
CALIBRATE = "calibrate"  # save the margins, show their pattern
DONE = "done"  # show the photo again


@admin_required
def calibrate_display() -> Any:
    """The safe margins of the display: saved and shown as a pattern on the frame
    (the service shows it like a photo, :meth:`Frame.calibrate`)."""
    frame = context().frame
    if request.method == "POST":
        check_csrf()
        _calibration_action(frame, request.form.get("action", ""))
        return redirect(request.path)
    config = frame.config
    return render_template(
        "calibration.html",
        values={name: config.getint(name) for name in CALIBRATION_NAMES},
        names=SAFE_MARGIN_ENTRIES,
        unsaved=config.unsaved,
    )


def _calibration_action(frame: Frame, action: str) -> None:
    if action == DONE:
        audit(who(), "display calibration done")
        frame.redisplay()
        flash("The frame shows the photo again after its refresh.", "success")
        return
    if action != CALIBRATE:
        abort(400)
    config = frame.config
    if config.unsaved:
        flash("Save or discard the changed settings first.")
        return
    apply_form(config, CALIBRATION_NAMES, request.form)
    try:
        config.verify_exceptions()
    except ConfigError as error:
        config.reload()  # nothing saved, nothing half-changed
        flash(f"Not saved: {error}")
        return
    config.save()
    audit(who(), "display safe margins saved, calibration pattern shown")
    frame.calibrate()
    flash("Saved. The frame shows the safe area after its refresh.", "success")


@admin_required
def export() -> Any:
    return send_file(
        context().frame.config_file.absolute(),
        as_attachment=True,
        download_name="config.cfg",
    )


def _import(path: str) -> None:
    frame = context().frame
    imported = config_manager.ConfigManager(path, paths.CONFIG_FILE_DEFAULT)
    imported.verify()
    imported.save(frame.config_file)
    frame.refresh()


@admin_required
def import_settings() -> Any:
    check_csrf()
    file = request.files.get("file")
    if file is None:
        flash("No settings file!")
        return redirect(url_for("settings_home"))
    handle, temporary = tempfile.mkstemp(suffix=".cfg")
    os.close(handle)
    try:
        file.save(temporary)
        _import(temporary)
        audit(who(), "settings imported")
        flash("File has been imported successfully!")
    except Exception as error:  # any problem of the file is shown to the user
        flash(f"Error importing settings file: {error}")
    finally:
        os.remove(temporary)
    return redirect(url_for("settings_home"))


# --------------------------------------------------------------------- plugins


@dataclass(frozen=True)
class OrderEntry:
    """A line of the execution order: ``plugins.<folder>`` and its plugin
    (``None``: the plugin couldn't be loaded)."""

    entry: str
    plugin: Plugin | None


def _loaded() -> list[Plugin]:
    frame = context().frame
    frame.refresh()
    return frame.plugins.plugins


def _plugin(plugins: list[Plugin], folder: str) -> Plugin:
    for plugin in plugins:
        if plugin.folder == folder:
            return plugin
    abort(404)


def moved(order: list[str], move: str) -> list[str]:
    """``order`` with the entry ``<index>:up`` / ``<index>:down`` moved one place
    (unchanged for anything else)."""
    index, _, direction = move.partition(":")
    step = {"up": -1, "down": 1}.get(direction)
    if not index.isdigit() or step is None:
        return order
    first, second = int(index), int(index) + step
    if not (0 <= first < len(order) and 0 <= second < len(order)):
        return order
    result = list(order)
    result[first], result[second] = result[second], result[first]
    return result


@admin_required
def plugins() -> Any:
    loaded = _loaded()
    if not loaded:
        return render_template(
            "plugins.html",
            not_loaded=context().frame.plugins.not_loaded,
            plugins=[],
            directory=context().frame.plugins.directory,
            site=PLUGINS_SITE,
        )
    return redirect(url_for("plugin_settings", folder=loaded[0].folder))


@admin_required
def plugin_settings(folder: str, section: str | None = None) -> Any:
    loaded = _loaded()
    plugin = _plugin(loaded, folder)
    config = plugin.config
    sections = config.get_sections()
    section = section or sections[0]
    if section not in sections:
        abort(404)
    names = config.get_section_properties(section)
    if request.method == "POST":
        check_csrf()
        apply_settings(config, names, f"settings of plugin {plugin.name} ({section})")
        return redirect(url_for("plugin_settings", folder=folder, section=section))
    return render_template(
        "plugins.html",
        not_loaded=context().frame.plugins.not_loaded,
        plugins=loaded,
        plugin=plugin,
        section=section,
        sections=sections,
        form=settings_form(config, names),
        reset_needed=reset_needed(config, names),
        unsaved=config.unsaved,
    )


@admin_required
def plugin_cadence(folder: str) -> Any:
    """The cadence of a source plugin (:mod:`epiframe.plugins.cadence`), also
    of a disabled one (it is set before the plugin is turned on)."""
    loaded = _loaded()
    plugin = _plugin(loaded, folder)
    if not plugin.is_source():
        abort(404)
    config = CadenceConfig(cadence_file(plugin))
    names = config.get_section_properties(CADENCE_SECTION)
    if request.method == "POST":
        check_csrf()
        apply_settings(config, names, f"cadence of plugin {plugin.name}")
        return redirect(url_for("plugin_cadence", folder=folder))
    return render_template(
        "plugins.html",
        not_loaded=context().frame.plugins.not_loaded,
        plugins=loaded,
        plugin=plugin,
        section=None,
        sections=plugin.config.get_sections(),
        cadence_page=True,
        form=settings_form(config, names),
        reset_needed=False,
        unsaved=config.unsaved,
    )


def _change_order(manager: PluginManager, order: list[str]) -> None:
    """A move button (``move``) or "Reset order" (``action=defaults``)."""
    if move := request.form.get("move"):
        manager.save_order(moved(order, move))
        audit(who(), "plugin order changed")
    elif request.form.get(ACTION) == "defaults":
        manager.save_order(sorted(order))
        audit(who(), "plugin order reset")


@admin_required
def plugin_order() -> Any:
    loaded = _loaded()
    manager = context().frame.plugins
    order = manager.read_order()
    if request.method == "POST":
        check_csrf()
        _change_order(manager, order)
        return redirect(url_for("plugin_order"))
    by_entry = {f"{manager.package}.{plugin.folder}": plugin for plugin in loaded}
    return render_template(
        "plugins.html",
        not_loaded=context().frame.plugins.not_loaded,
        plugins=loaded,
        order=[OrderEntry(entry, by_entry.get(entry)) for entry in order],
    )


def register(app: Flask) -> None:
    """Add the pages to ``app``."""
    pages = (
        ("/", index, ("GET",)),
        ("/login", login, GET_POST),
        ("/logout", logout, ("GET",)),
        ("/tools", tools, ("GET",)),
        ("/diagnostics", diagnostics_page, ("GET",)),
        ("/logs", logs, ("GET",)),
        ("/stats", stats, ("GET",)),
        ("/api-docs", api_docs, ("GET",)),
        ("/api-docs/public", api_docs_public, ("GET",)),
        ("/settings", settings_home, ("GET",)),
        ("/settings/<section>", settings, GET_POST),
        ("/calibrate-display", calibrate_display, GET_POST),
        ("/plugins", plugins, ("GET",)),
        ("/plugins/order", plugin_order, GET_POST),
        ("/plugins/<folder>", plugin_settings, GET_POST),
        ("/plugins/<folder>/<section>", plugin_settings, GET_POST),
        ("/plugins/<folder>/source/cadence", plugin_cadence, GET_POST),
        ("/export", export, ("GET",)),
        ("/import", import_settings, ("POST",)),
        ("/_upload_photo", upload_photo_page, ("POST",)),
    )
    for rule, view, methods in pages:
        app.add_url_rule(rule, view_func=view, methods=methods)
