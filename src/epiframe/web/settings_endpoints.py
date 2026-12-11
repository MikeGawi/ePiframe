"""The settings of ePiframe over the REST API (``/api/settings``).

They are read from and saved to the configuration file, so changes that wait
unsaved in the settings forms of the WebUI are never shown or saved by the way.
"""

from dataclasses import dataclass, field
from http import HTTPStatus

from epiframe.config.base import ConfigBase
from epiframe.config.changes import Change, ChangeError
from epiframe.config.property import Choice
from epiframe.config.secrets import shown_value
from epiframe.core.audit import audit
from epiframe.service.frame import UnsavedSettings
from epiframe.web.actor import who
from epiframe.web.api import ApiError, api, doc
from epiframe.web.context import context
from epiframe.web.extensions import Route

BAD_REQUEST = HTTPStatus.BAD_REQUEST
CONFLICT = HTTPStatus.CONFLICT
NOT_FOUND = HTTPStatus.NOT_FOUND
URL = "/api/settings"


@dataclass(frozen=True)
class Setting:
    name: str = field(metadata=doc("The name, e.g. slide_interval"))
    value: str = field(
        metadata=doc(
            "The value as in the configuration file (switches: 1 or 0); <hidden>: a"
            " secret (password, key, token) that is set"
        )
    )
    default: str = field(metadata=doc("The default value"))
    type: str = field(
        metadata=doc(
            "STRING, FILE, INTEGER, FLOAT, BOOLEAN, STRING_LIST, INT_LIST (comma"
            " separated) or PASSWORD"
        )
    )
    choices: list[str] = field(metadata=doc("The possible values; empty: any"))
    minimum: float | None = field(metadata=doc("The lowest value of a number"))
    maximum: float | None = field(metadata=doc("The highest value of a number"))
    active: bool = field(
        metadata=doc("Used now; false: it depends on another setting (e.g. a switch)")
    )
    restart: bool = field(
        metadata=doc("A change is used after a restart of the service")
    )
    description: str = field(metadata=doc("The help text"))


@dataclass(frozen=True)
class Section:
    name: str = field(metadata=doc("The name, e.g. Display"))
    settings: list[Setting]


@dataclass(frozen=True)
class Settings:
    sections: list[Section] = field(metadata=doc("In the order of the WebUI"))


@dataclass(frozen=True)
class SectionPath:
    section: str = field(metadata=doc("The name of the section, in any case"))


@dataclass(frozen=True)
class SettingsChange:
    changed: list[str] = field(metadata=doc("The settings with a new value"))
    restart: list[str] = field(
        metadata=doc(
            "Those of them used after a restart of the service (/api/action=restart)"
        )
    )
    warnings: dict[str, str] = field(
        metadata=doc("Saved, but suspicious: a message by the name of the setting")
    )


def _setting(config: ConfigBase, name: str) -> Setting:
    prop = config.get_property(name)
    return Setting(
        name=name,
        value=shown_value(config, name),
        default=str(config.get_default(name)),
        type=prop.type.value,
        choices=[str(choice) for choice in prop.choices],
        minimum=prop.min_value,
        maximum=prop.max_value,
        active=prop.is_active(config),
        restart=prop.reset_needed,
        description=config.get_comment(name),
    )


def _section(config: ConfigBase, name: str) -> Section:
    names = config.get_section_properties(name)
    return Section(name, [_setting(config, entry) for entry in names])


@api(
    "Settings",
    description="The saved settings of the frame with their possible values and help"
    " texts. Secrets (the Telegram token, the OpenWeather key) are hidden.",
    response=Settings,
)
def get_settings() -> Settings:
    config = context().frame.saved_config()
    return Settings([_section(config, name) for name in config.get_sections()])


@api(
    "Settings of a section",
    description="The saved settings of one section, e.g. Display.",
    path=SectionPath,
    response=Section,
    errors=(NOT_FOUND,),
)
def get_section_settings(path: SectionPath) -> Section:
    config = context().frame.saved_config()
    for name in config.get_sections():
        if name.lower() == path.section.lower():
            return _section(config, name)
    raise ApiError(f"Unknown section {path.section!r}!", NOT_FOUND)


@api(
    "Change settings",
    description='A JSON object with the new values by name, e.g. `{"slide_interval":'
    ' 1800, "show_weather": false}`; the other settings stay. The values are checked'
    " as in the WebUI; when any is wrong nothing is saved and `errors` has a message"
    " for each. Refused (409) while the WebUI has unsaved changes of the settings.",
    body=dict[str, str | int | float | bool],
    response=SettingsChange,
    errors=(BAD_REQUEST, CONFLICT),
)
def change_settings(body: dict[str, Choice]) -> SettingsChange:
    frame = context().frame
    try:
        done = frame.change_settings(body)
    except UnsavedSettings as error:
        raise ApiError(str(error), CONFLICT) from error
    except ChangeError as error:
        raise ApiError(str(error), errors=error.errors) from error
    if done.changed:
        audit(who(), f"settings changed: {_summary(frame.saved_config(), done)}")
    return SettingsChange(done.changed, done.restart, done.warnings)


def _summary(config: ConfigBase, done: Change) -> str:
    """``slide_interval=1800, token=<hidden>`` for the log."""
    return ", ".join(f"{name}={shown_value(config, name)}" for name in done.changed)


ROUTES = (
    Route(URL, get_settings),
    Route(URL, change_settings, ("PATCH",)),
    Route(f"{URL}/<section>", get_section_settings),
)
