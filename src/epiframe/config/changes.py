"""Changes of single configuration entries from outside the WebUI forms (the
REST API, the Telegram bot).

:func:`change` sets the new values in a configuration and checks them with the
same rules as the forms (:class:`ConfigProperty`). All or nothing: with any
error nothing may be saved, and every error is reported, not only the first.
Checked are the entries the change can make invalid: the changed ones (also when
they aren't used now), those that depend on them and those checked together with
them. So a check that needs the network (the Telegram token) doesn't run when
something else changes.
"""

import dataclasses
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from epiframe.config.base import ConfigBase
from epiframe.config.property import (
    Choice,
    ConfigError,
    ConfigProperty,
    ConfigWarning,
    PropertyType,
    boolean_value,
)
from epiframe.config.secrets import HIDDEN, is_secret

ON_OFF = ("0", "1")
UNSAVED = "The settings have unsaved changes in the WebUI: save or discard them first."


class UnsavedSettings(Exception):
    """Somebody is changing the settings in the WebUI."""

    def __init__(self) -> None:
        super().__init__(UNSAVED)


class ChangeError(ConfigError):
    """The change is refused; ``errors``: the message of every wrong entry."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__(" ".join(errors.values()))
        self.errors = errors


@dataclass(frozen=True)
class Change:
    """What :func:`change` did: the names of the entries with a new value, those
    of them used only after a restart of the service, and the warnings."""

    changed: list[str] = field(default_factory=list)
    restart: list[str] = field(default_factory=list)
    warnings: dict[str, str] = field(default_factory=dict)


def change(config: ConfigBase, values: Mapping[str, Choice]) -> Change:
    """Set ``values`` in ``config`` (not saved yet).

    Raises :class:`ChangeError`; ``config`` must not be saved then.
    """
    changed = _set_values(config, values)
    errors, warnings = _check(config, changed)
    if errors:
        raise ChangeError(errors)
    restart = [name for name in changed if config.get_property(name).reset_needed]
    return Change(changed, restart, warnings)


def _set_values(config: ConfigBase, values: Mapping[str, Choice]) -> list[str]:
    errors: dict[str, str] = {}
    changed = []
    for name, value in values.items():
        try:
            text = _text(config, name, value)
        except ConfigError as error:
            errors[name] = str(error)
            continue
        if text != config.get(name):
            config.set(name, text)
            changed.append(name)
    if errors:
        raise ChangeError(errors)
    return changed


def _text(config: ConfigBase, name: str, value: Choice) -> str:
    """``value`` as it is written in the file."""
    switch = _property(config, name).type == PropertyType.BOOLEAN
    if isinstance(value, bool):
        value = _switch_text(name, value, switch)
    text = _line(name, str(value))
    if text == HIDDEN and is_secret(config, name):
        return config.get(name)  # a secret sent back as it was read
    return boolean_value(text) if switch else text


def _property(config: ConfigBase, name: str) -> ConfigProperty:
    for prop in config.settings:
        if prop.name == name:
            return prop
    raise ConfigError(f"Unknown setting {name!r}!")


def _switch_text(name: str, value: bool, switch: bool) -> str:
    if not switch:
        raise ConfigError(f"{name} configuration entry is not an on/off switch!")
    return ON_OFF[value]


def _line(name: str, value: str) -> str:
    text = value.strip()
    if len(text.splitlines()) > 1:  # the next line would be another entry
        raise ConfigError(f"{name} configuration entry should be a single line!")
    return text


def _check(
    config: ConfigBase, changed: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """The errors and the warnings of the entries the change can make invalid."""
    errors, warnings = _messages(config, _changed(config, changed))
    if errors:  # the others would only repeat them (e.g. a wrong switch)
        return errors, warnings
    return _messages(config, _related(config, set(changed)), warnings)


def _messages(
    config: ConfigBase,
    properties: Iterable[ConfigProperty],
    warnings: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    errors: dict[str, str] = {}
    warnings = dict(warnings or {})
    for prop in properties:
        try:
            prop.validate(config)
        except ConfigWarning as warning:
            warnings[prop.name] = _message(config, prop.name, warning)
        except ConfigError as error:
            errors[prop.name] = _message(config, prop.name, error)
    return errors, warnings


def _changed(config: ConfigBase, names: list[str]) -> Iterator[ConfigProperty]:
    """The changed entries, checked also when they aren't used now (they would
    fail once they are); such an entry may be emptied."""
    for name in names:
        prop = config.get_property(name)
        yield dataclasses.replace(prop, dependency=None) if config.get(name) else prop


def _related(config: ConfigBase, changed: set[str]) -> Iterator[ConfigProperty]:
    for prop in config.settings:
        if prop.name not in changed and changed & _needs(prop):
            yield prop


def _needs(prop: ConfigProperty) -> set[str]:
    """The other entries that decide whether the value of ``prop`` is valid."""
    together = prop.cross_check.names if prop.cross_check else ()
    return {*together, *filter(None, (prop.dependency, prop.needed_by))}


def _message(config: ConfigBase, name: str, error: ConfigError) -> str:
    """The message without the secret: an error of the Telegram connection may
    name its address with the token."""
    text = str(error)
    if is_secret(config, name) and config.get(name):
        return text.replace(config.get(name), HIDDEN)
    return text
