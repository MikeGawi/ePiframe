"""The *Choose the display* page of the WebUI (from Settings > Display): one choice
from the list of displays sets its type, driver, colors and size, and the test
pattern on the frame shows whether they are right."""

from typing import Any

from flask import Flask, abort, flash, redirect, render_template, request

from epiframe.config.base import ConfigBase
from epiframe.config.property import ConfigError
from epiframe.core.audit import audit
from epiframe.display import models
from epiframe.display.options import DisplayType, EpaperType
from epiframe.service.frame import Frame
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

SAVE = "save"  # save the chosen display
PATTERN = "pattern"  # the same, then show the test pattern
DONE = "done"  # show the photo again
KEPT = ""  # the choice that keeps the settings (HDMI, a display not listed)


def display_name(config: ConfigBase) -> str:
    """The display the settings describe."""
    if DisplayType.is_hdmi(config.get("display_type")):
        return "HDMI"
    model = models.current(config)
    if model:
        return f"{model.maker} {model.label}"
    return f"{config.get('display')} (set by hand)"


@level_required(Level.ADMIN)
def choose_display() -> Any:
    frame = context().frame
    if request.method == "POST":
        check_csrf()
        _act(frame, request.form.get(ACTION, ""))
        return redirect(request.path)
    return render_template("display.html", **choices(frame.config))


def choices(config: ConfigBase) -> dict[str, Any]:
    """What the pages with the list of displays show."""
    return {
        "groups": {
            maker: [model for model in models.MODELS if model.maker is maker]
            for maker in EpaperType
        },
        "current": models.current(config),
        "name": display_name(config),
        "problems": models.mismatches(config),
        "unsaved": config.unsaved,
    }


def _act(frame: Frame, action: str) -> None:
    if action == DONE:
        audit(who(), "test pattern done")
        frame.redisplay()
        flash("The frame shows the photo again after its refresh.", "success")
        return
    if action not in (SAVE, PATTERN):
        abort(400)
    if not save_display(frame, request.form.get("display", KEPT)):
        return
    if action == PATTERN:
        show_pattern(frame)


def show_pattern(frame: Frame) -> None:
    audit(who(), "test pattern shown")
    frame.test_pattern()
    flash("The frame shows the test pattern after its refresh.", "success")


def save_display(frame: Frame, key: str) -> bool:
    """Save the chosen display; whether the settings are fine now."""
    config = frame.config
    if config.unsaved:
        flash("Save or discard the changed settings first.")
        return False
    if key == KEPT:
        return True
    model = models.find(key)
    if model is None:
        abort(400)
    model.apply(config)
    try:
        config.verify_exceptions()
    except ConfigError as error:
        config.reload()  # nothing saved, nothing half-changed
        flash(f"Not saved: {error}")
        return False
    config.save()
    audit(who(), f"display set: {model.label}")
    flash(f"Saved: {model.maker} {model.label}.", "success")
    return True


def register(app: Flask) -> None:
    app.add_url_rule(
        "/choose-display", view_func=choose_display, methods=("GET", "POST")
    )
