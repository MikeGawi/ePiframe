"""The settings forms of the WebUI (ePiframe's and the plugins' ``config.cfg``).

Changes stay in the configuration object in memory until they are saved: a page
posts the values of its section together with the pressed button, ``action``
(``save``, ``cancel`` or ``defaults``) or ``reset`` (the name of one entry to
reset to its default value). The fields carry what the page needs as HTML
attributes: Bootstrap classes, ``data-depends-on``/``data-depends-values`` of an
entry used only with a value of another one (disabled while it isn't),
``data-restart`` of an entry used only after a service restart and the id of
the help text.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from flask import flash, session
from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    Field,
    FloatField,
    IntegerField,
    SelectChoice,
    SelectField,
    StringField,
)
from wtforms.widgets import NumberInput, PasswordInput

from epiframe.config.base import ConfigBase
from epiframe.config.property import (
    ConfigError,
    ConfigProperty,
    ConfigWarning,
    PropertyType,
)

ACTION = "action"  # the button of the whole section
RESET = "reset"  # the button of one entry
CONTROL = "form-control"
SELECT = "form-select"
CHECKBOX = "form-check-input"
INVALID = " is-invalid"
FALSE_VALUES = (0, "0", "")
CHOICE_TYPES = (PropertyType.STRING, PropertyType.INTEGER, PropertyType.FLOAT)
FieldFactory = Callable[[ConfigProperty, dict[str, Any]], Field]


def label(config: ConfigBase, name: str) -> str:
    """``local_path`` → ``Local Path``."""
    config.get_property(name)
    return name.replace("_", " ").title()


def help_id(name: str) -> str:
    """The id of the help text of an entry (``aria-describedby`` of its field)."""
    return f"{name}-help"


def _render(config: ConfigBase, prop: ConfigProperty) -> dict[str, str]:
    render = {"class": CONTROL, "aria-describedby": help_id(prop.name)}
    if prop.reset_needed:
        render["data-restart"] = "true"  # used after a service restart
    if prop.dependency:
        render |= {
            "data-depends-on": prop.dependency,
            "data-depends-values": json.dumps(prop.dependency_values),
        }
        if not prop.is_active(config):
            render["disabled"] = "disabled"
    return render


def _select(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    options["render_kw"]["class"] = SELECT
    # WTForms >= 3.3 silently drops int choices and deprecates tuples
    choices = [SelectChoice(value=value, label=str(value)) for value in prop.choices]
    return SelectField(choices=choices, **options)


def _integer(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    widget = NumberInput(min=prop.min_value, max=prop.max_value)
    return IntegerField(widget=widget, **options)


def _float(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    widget = NumberInput(min=prop.min_value, max=prop.max_value, step="0.1")
    return FloatField(widget=widget, **options)


def _boolean(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    options["render_kw"] |= {"class": CHECKBOX, "role": "switch"}
    return BooleanField(false_values=FALSE_VALUES, **options)


def _text(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    return StringField(**options)


def _password(prop: ConfigProperty, options: dict[str, Any]) -> Field:
    return StringField(widget=PasswordInput(hide_value=False), **options)


FIELDS: dict[PropertyType, FieldFactory] = {
    PropertyType.STRING: _text,
    PropertyType.INTEGER: _integer,
    PropertyType.FLOAT: _float,
    PropertyType.INT_LIST: _text,
    PropertyType.STRING_LIST: _text,
    PropertyType.FILE: _text,
    PropertyType.BOOLEAN: _boolean,
    PropertyType.PASSWORD: _password,
}


def _factory(prop: ConfigProperty) -> FieldFactory:
    if prop.choices and prop.type in CHOICE_TYPES:
        return _select
    return FIELDS[prop.type]


def _field(config: ConfigBase, name: str) -> Field:
    prop = config.get_property(name)
    options = {
        "label": label(config, name),
        "default": config.get_default(name),
        "description": config.get_comment(name),
        "render_kw": _render(config, prop),
    }
    return _factory(prop)(prop, options)


def _value(config: ConfigBase, name: str) -> str | int:
    is_boolean = config.get_property(name).type == PropertyType.BOOLEAN
    return config.getint(name) if is_boolean else config.get(name)


def _mark_error(config: ConfigBase, field: Any, name: str) -> None:
    try:
        config.validate(name)
    except ConfigWarning:
        return
    except ConfigError as error:
        field.errors = [str(error)]
        field.render_kw["class"] += INVALID


def settings_form(config: ConfigBase, names: Iterable[str]) -> Any:
    """The form of the entries ``names`` with their current values and errors."""

    class SettingsForm(FlaskForm):  # type: ignore[misc]  # flask_wtf is untyped
        pass

    names = list(names)
    for name in names:
        setattr(SettingsForm, name, _field(config, name))
    form = SettingsForm(data={name: _value(config, name) for name in names})
    for name in names:
        _mark_error(config, getattr(form, name), name)
    return form


def reset_needed(config: ConfigBase, names: Iterable[str]) -> bool:
    """Whether changing one of the entries needs a service restart."""
    return any(config.get_property(name).reset_needed for name in names)


# ------------------------------------------------------------------ posted forms


def _set_value(config: ConfigBase, name: str, form: Mapping[str, str]) -> None:
    if config.get_property(name).type == PropertyType.BOOLEAN:
        config.set(name, "1" if form.get(name) == "y" else "0")
    elif name in form:
        config.set(name, form[name])


def _set_values(
    config: ConfigBase, names: Iterable[str], form: Mapping[str, str]
) -> None:
    """Take the posted values; an entry that isn't used with the new values
    keeps its value (its field is disabled, so the browser doesn't send it and an
    unchecked box would turn it off)."""
    # the independent entries first: they decide which dependent ones are used
    for name in sorted(names, key=lambda name: _depends(config, name)):
        if config.get_property(name).is_active(config):
            _set_value(config, name, form)


def _depends(config: ConfigBase, name: str) -> bool:
    return bool(config.get_property(name).dependency)


def _reset(config: ConfigBase, names: Iterable[str]) -> None:
    for name in names:
        config.set(name, str(config.get_default(name)))


def _save(config: ConfigBase, names: Iterable[str]) -> None:
    try:
        config.verify_warnings()
    except ConfigWarning as warning:
        flash(str(warning))
    try:
        config.verify_exceptions()
    except ConfigError:
        session.pop("_flashes", None)  # the page shows the errors
        return
    config.save()


def _cancel(config: ConfigBase, names: Iterable[str]) -> None:
    config.reload()


ACTIONS: dict[str, Callable[[ConfigBase, list[str]], None]] = {
    "save": _save,
    "defaults": _reset,
    "cancel": _cancel,
}


def apply_form(
    config: ConfigBase, names: Iterable[str], form: Mapping[str, str]
) -> None:
    """Take the posted values of ``names`` and do what the pressed button says."""
    names = list(names)
    _set_values(config, names, form)
    single = form.get(RESET)
    if single in names:
        _reset(config, [single])
        return
    handle = ACTIONS.get(form.get(ACTION, ""))
    if handle:
        handle(config, names)
