"""The *Setup* of the WebUI (``/setup``): the first steps of a new frame.

A login (the first user), the display with its test pattern and the way it hangs,
the photo source, a test photo. On a new frame
(:class:`~epiframe.core.first_setup.FirstSetup`) the home page leads here until
the setup is finished or skipped; later it is a link in the settings. Every step
can be left out, and every step is also a normal settings page.
"""

from collections.abc import Callable
from typing import Any

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_login import login_user
from werkzeug.wrappers import Response

from epiframe.config.base import ConfigBase
from epiframe.config.changes import ChangeError, UnsavedSettings
from epiframe.core.audit import audit
from epiframe.core.first_setup import FirstSetup
from epiframe.service.welcome import photo_count
from epiframe.sources.local import create_directory
from epiframe.users.store import UserError
from epiframe.web import display_page
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

USER, DISPLAY, SOURCE, PHOTO = "user", "display", "source", "photo"
TITLES = {
    USER: "Login",
    DISPLAY: "Display",
    SOURCE: "Photos",
    PHOTO: "Test photo",
}
NEXT = "next"  # to the next step, nothing saved
LEAVE = "leave"  # end the setup

Values = dict[str, str]
# how the frame hangs: the choice, its text and its settings
ORIENTATIONS: dict[str, tuple[str, Values]] = {
    "horizontal": ("Horizontal", {"horizontal": "1", "turned": "0"}),
    "turned": ("Horizontal, upside down", {"horizontal": "1", "turned": "1"}),
    "right": ("Vertical, turned right (90°)", {"horizontal": "0", "rotation": "90"}),
    "left": ("Vertical, turned left (270°)", {"horizontal": "0", "rotation": "270"}),
}


def orientation(config: ConfigBase) -> str:
    """The choice of :data:`ORIENTATIONS` the settings describe."""
    for choice, (_, values) in ORIENTATIONS.items():
        if all(config.get(name) == value for name, value in values.items()):
            return choice
    return ""


def steps() -> list[str]:
    """The steps of this frame: with users there is a login already."""
    names = list(TITLES)
    return names[1:] if context().users.login_needed() else names


def _next(step: str) -> str:
    """The step after ``step`` (the user step may have just left the list)."""
    names = list(TITLES)
    return names[min(names.index(step) + 1, len(names) - 1)]


def _to(step: str) -> Response:
    FirstSetup().go(step)
    return redirect(url_for("setup_step", step=step))


def _change(values: Values) -> bool:
    """Save the settings; whether they are fine."""
    try:
        done = context().frame.change_settings(values)
    except UnsavedSettings:
        flash("Save or discard the changed settings first.")
        return False
    except ChangeError as error:
        flash(f"Not saved: {error}")
        return False
    if done.changed:
        audit(who(), f"setup: {', '.join(done.changed)} changed")
    return True


# ---------------------------------------------------------------------- actions


def _add_user() -> str:
    form = request.form
    password = form.get("password", "")
    if not password or password != form.get("repeated", ""):
        flash("Not added: type the same password twice.")
        return USER
    users = context().users
    if users.login_needed():  # added meanwhile, e.g. in another tab
        return DISPLAY
    try:
        user = users.add(form.get("username", "").strip(), password)
    except UserError as error:
        flash(f"Not added: {error}")
        return USER
    login_user(user)
    audit(who(), "first user added")
    flash("The WebUI asks for this login from now on.", "success")
    return DISPLAY


def _save_display() -> bool:
    """Save the display and how the frame hangs; whether they are fine."""
    frame = context().frame
    if not display_page.save_display(frame, request.form.get("display", "")):
        return False
    _, values = ORIENTATIONS.get(request.form.get("orientation", ""), ("", {}))
    return _change(values)


def _pattern() -> str:
    if _save_display():
        display_page.show_pattern(context().frame)
    return DISPLAY


def _display() -> str:
    return SOURCE if _save_display() else DISPLAY


def _source() -> str:
    """The local folder (Google Drive and the plugins have their own pages)."""
    values = {"use_local": "1" if "use_local" in request.form else "0"}
    folder = request.form.get("local_path", "").strip()
    if values["use_local"] == "1":
        values["local_path"] = folder
        try:
            create_directory(folder)
        except OSError as error:
            flash(f"Not saved: the folder can't be created: {error}")
            return SOURCE
    return PHOTO if _change(values) else SOURCE


def _show_photo() -> str:
    audit(who(), "setup: test photo")
    context().frame.next_photo()
    flash("The frame gets a photo and shows it after its refresh.", "success")
    return PHOTO


# the actions of each step: what they do, then the step to go to
ACTIONS: dict[str, dict[str, Callable[[], str]]] = {
    USER: {"add": _add_user},
    DISPLAY: {"pattern": _pattern, "save": _display},
    SOURCE: {"save": _source},
    PHOTO: {"show": _show_photo},
}


def _act(step: str) -> Response:
    action = request.form.get(ACTION, "")
    if action == LEAVE:
        FirstSetup().finish()
        audit(who(), "setup ended")
        return redirect("/")
    if action == NEXT:
        return _to(_next(step))
    if action not in ACTIONS[step]:
        abort(400)
    return _to(ACTIONS[step][action]())


# ------------------------------------------------------------------------ pages


def _page(step: str) -> str:
    frame = context().frame
    frame.refresh()
    config = frame.config
    return render_template(
        "setup.html",
        step=step,
        steps=steps(),
        titles=TITLES,
        config=config,
        orientations=ORIENTATIONS,
        orientation=orientation(config),
        photos=photo_count(frame),
        sources=frame.plugins.sources(),
        **display_page.choices(config),
    )


@level_required(Level.ADMIN)
def setup() -> Any:
    """Go on with the setup, or start it again."""
    step, names = FirstSetup().step, steps()
    return redirect(url_for("setup_step", step=step if step in names else names[0]))


@level_required(Level.ADMIN)
def setup_step(step: str) -> Any:
    if step not in TITLES:
        abort(404)
    if request.method == "POST":
        check_csrf()
        return _act(step)
    if step not in steps():
        return redirect(url_for("setup"))
    return _page(step)


def register(app: Flask) -> None:
    app.add_url_rule("/setup", view_func=setup)
    app.add_url_rule("/setup/<step>", view_func=setup_step, methods=("GET", "POST"))
