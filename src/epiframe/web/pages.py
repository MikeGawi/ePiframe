"""The WebUI pages (server-rendered on templates/base.html)."""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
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
from flask_wtf.csrf import validate_csrf
from PIL import Image
from wtforms import ValidationError

from epiframe.config import manager as config_manager
from epiframe.config import paths
from epiframe.config.property import ConfigError
from epiframe.core.releases import update_hint
from epiframe.display.base import DisplayError
from epiframe.display.calibration import calibration_image
from epiframe.display.process import DisplayProcess
from epiframe.plugins.base import Plugin
from epiframe.plugins.manager import PluginManager
from epiframe.processing.orientation import (
    SAFE_MARGIN_ENTRIES,
    Orientation,
    SafeMargins,
)
from epiframe.service.frame import Frame
from epiframe.stats.metrics import GROUPS
from epiframe.stats.store import Period
from epiframe.users.store import UserError
from epiframe.version import VERSION
from epiframe.web.api import ApiError, login_required
from epiframe.web.context import context
from epiframe.web.endpoints import save_upload
from epiframe.web.forms import apply_form, reset_needed, settings_form
from epiframe.web.status import new_version

PLUGINS_SITE = "https://github.com/MikeGawi/ePiframe_plugin"
# the API docs page loads fonts and data only from the frame
API_DOCS_POLICY = "font-src 'self'; connect-src 'self'"
GET_POST = ("GET", "POST")
POWER_OFF = "poweroff"  # the action of the Power Off button
DRIVE_SECTION = "Sources"  # its page links to the Google Drive setup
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
    username = request.form.get("username")
    if not username:
        flash("Please fill in all required data!")
        return redirect("/")
    try:
        user = context().users.authenticate(username, request.form.get("password", ""))
    except UserError:
        flash("Please check your login details and try again!")
        return redirect("/")
    login_user(user, remember=bool(request.form.get("remember")))
    return redirect("/")


@login_required
def logout() -> Any:
    logout_user()
    return redirect("/")


# ---------------------------------------------------------------- simple pages


@login_required
def index() -> Any:
    return render_template("index.html", version=VERSION)


@login_required
def tools() -> Any:
    ctx = context()
    actions = ctx.actions
    release = new_version(ctx.frame)
    buttons = [action for action in actions.values() if action.button]
    # the page shows it apart from the other buttons
    return render_template(
        "tools.html",
        actions=buttons,
        power_off=actions.get(POWER_OFF),
        release=release,
        update_instructions=update_hint(release) if release else "",
    )


@login_required
def logs() -> Any:
    return render_template("logs.html")


@login_required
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
    with the API key of the user (filled in for "Try")."""
    return _api_docs_page("api_docs.html")


def api_docs_public() -> Any:
    """The same documentation on its own page without the menu, public like the
    document; "Try" needs the API key (filled in for a logged-in user)."""
    return _api_docs_page("api_docs_public.html")


@login_required
def stats() -> Any:
    # the value of a choice: its metrics, as the endpoint takes them
    groups = {",".join(metrics): name for name, metrics in GROUPS.items()}
    return render_template(
        "stats.html", version=VERSION, groups=groups, periods=PERIOD_LABELS
    )


@login_required
def upload_photo_page() -> Any:
    """The upload form of the home page (the REST API answers JSON instead)."""
    file = request.files.get("file")
    try:
        if file is None:
            raise ApiError("No file!")
        save_upload(context().frame, file)
    except ApiError as error:
        flash(error.message)
    return redirect("/")


# -------------------------------------------------------------------- settings


def check_csrf() -> None:
    """``400`` for a posted form without the token of the session (a form sent
    by another site)."""
    if not current_app.config.get("WTF_CSRF_ENABLED", True):
        return
    try:
        validate_csrf(request.form.get("csrf_token"))
    except ValidationError:
        abort(400, "The form has expired, reload the page and try again.")


@login_required
def settings_home() -> Any:
    frame = context().frame
    frame.refresh()
    return redirect(url_for("settings", section=frame.config.get_sections()[0]))


@login_required
def settings(section: str) -> Any:
    config = context().frame.config
    if section not in config.get_sections():
        abort(404)
    names = config.get_section_properties(section)
    if request.method == "POST":
        check_csrf()
        apply_form(config, names, request.form)
        return redirect(request.path)
    return render_template(
        "settings.html",
        form=settings_form(config, names),
        drive_setup=section == DRIVE_SECTION,
        display_calibration=section == "Display",
        section=section,
        sections=config.get_sections(),
        reset_needed=reset_needed(config, names),
        unsaved=config.unsaved,
        version=VERSION,
    )


CALIBRATION_NAMES = (*SAFE_MARGIN_ENTRIES, "safe_margin_image")


def _restore_calibration(frame: Frame) -> None:
    photo = frame.current_file()
    if photo is not None:
        DisplayProcess(lambda: frame.config).show(photo)


def _preview_calibration(frame: Frame, image: Image.Image) -> None:
    config = frame.config
    path = Path(config.get("photo_convert_path")) / "safe-margin-calibration.bmp"
    with tempfile.NamedTemporaryFile(
        dir=path.parent, suffix=".bmp", delete=False
    ) as temp:
        temporary = Path(temp.name)
    try:
        image.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    DisplayProcess(lambda: config).show(path)
    flash("Calibration box displayed. Check all four sides on the frame.")


def _calibration_action(frame: Frame, values: dict[str, int]) -> Any:
    check_csrf()
    if frame.busy:
        flash("Wait for the current photo change to finish, then try again.")
        return None
    if frame.config.unsaved:
        flash("Save or discard your pending settings changes first.")
        return None
    action = request.form.get("action")
    if action == "restore":
        _restore_calibration(frame)
        return redirect(url_for("settings", section="Display"))
    if action not in ("preview", "save"):
        abort(400)
    return _apply_calibration(frame, action, values)


def _apply_calibration(frame: Frame, action: str, values: dict[str, int]) -> Any:
    config = frame.config
    values.update(_submitted_margins())
    values["safe_margin_image"] = int("safe_margin_image" in request.form)
    margins = SafeMargins(*(values[name] for name in SAFE_MARGIN_ENTRIES))
    size = (config.getint("image_width"), config.getint("image_height"))
    image = calibration_image(size, Orientation.from_config(config), margins)
    if action == "preview":
        _preview_calibration(frame, image)
        return None
    return _save_calibration(frame, values)


def _submitted_margins() -> dict[str, int]:
    return {name: int(request.form.get(name, "")) for name in SAFE_MARGIN_ENTRIES}


def _save_calibration(frame: Frame, values: dict[str, int]) -> Any:
    config = frame.config
    apply_form(
        config,
        CALIBRATION_NAMES,
        {
            **{name: str(value) for name, value in values.items()},
            "safe_margin_image": "y" if values["safe_margin_image"] else "",
            "action": "save",
        },
    )
    if config.unsaved:
        flash("Settings could not be saved. Check the Display settings.")
        return None
    frame.redisplay()
    return redirect(url_for("settings", section="Display"))


def _submit_calibration(frame: Frame, values: dict[str, int]) -> Any:
    try:
        return _calibration_action(frame, values)
    except (ConfigError, DisplayError, ValueError, OSError) as error:
        flash(f"Calibration failed: {error}")
        return None


@login_required
def calibrate_display() -> Any:
    """Preview a physical safe-area border without saving the submitted values."""
    frame = context().frame
    frame.refresh()
    values = {name: frame.config.getint(name) for name in CALIBRATION_NAMES}
    if request.method == "POST":
        response = _submit_calibration(frame, values)
        if response is not None:
            return response
    return render_template("calibration.html", values=values, names=SAFE_MARGIN_ENTRIES)


@login_required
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


@login_required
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


@login_required
def plugins() -> Any:
    loaded = _loaded()
    if not loaded:
        return render_template(
            "plugins.html",
            plugins=[],
            directory=context().frame.plugins.directory,
            site=PLUGINS_SITE,
        )
    return redirect(url_for("plugin_settings", folder=loaded[0].folder))


@login_required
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
        apply_form(config, names, request.form)
        return redirect(url_for("plugin_settings", folder=folder, section=section))
    return render_template(
        "plugins.html",
        plugins=loaded,
        plugin=plugin,
        section=section,
        sections=sections,
        form=settings_form(config, names),
        reset_needed=reset_needed(config, names),
        unsaved=config.unsaved,
    )


def _change_order(manager: PluginManager, order: list[str]) -> None:
    """A move button (``move``) or "Reset order" (``action=defaults``)."""
    if move := request.form.get("move"):
        manager.save_order(moved(order, move))
    elif request.form.get("action") == "defaults":
        manager.save_order(sorted(order))


@login_required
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
        ("/export", export, ("GET",)),
        ("/import", import_settings, ("POST",)),
        ("/_upload_photo", upload_photo_page, ("POST",)),
    )
    for rule, view, methods in pages:
        app.add_url_rule(rule, view_func=view, methods=methods)
