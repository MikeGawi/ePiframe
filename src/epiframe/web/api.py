"""REST API endpoints: one declaration per endpoint.

A view of the REST API is decorated with :func:`api`; the declaration names the
dataclasses of its parameters and result::

    @dataclass(frozen=True)
    class ImageQuery:
        thumb: bool = field(default=False, metadata=doc("The thumbnail"))

    @api("The displayed photo", query=ImageQuery, media_type="image/*")
    def get_image(query: ImageQuery) -> Response: ...

From the declaration the decorator:

- requires the login (the WebUI session or the API key, see
  :mod:`epiframe.web.auth`) of a user with the ``level`` of the endpoint
  (default admin: an endpoint names a lower level itself), unless it is
  ``public=True`` (e.g. the OpenAPI document: it describes the API, the same
  for every frame); a lower level is answered with ``403``;
- parses the path, query and form values into the dataclasses (``query=``,
  ``path=``, ``form=``) and passes them to the view as keyword arguments of the
  same names; a ``body=`` type (``dict[str, ...]``) takes a JSON object with
  values of these types; bad input is answered with ``400`` and
  ``{"error": "<message>"}``;
- answers a returned dataclass as JSON (other results, e.g. files, are passed
  through) and :class:`ApiError` raised by the view as ``{"error": ...}``;
- keeps the declaration on the view for the OpenAPI document
  (:mod:`epiframe.web.openapi`) and for the protection against cross-site
  requests (:mod:`epiframe.web.csrf`): a GET endpoint that changes something
  says ``changes=True`` (other methods always count as changes).

Field types: ``str``, ``int``, ``float``, ``bool``, ``Enum``, ``list[...]``
(comma separated in a query), ``X | None``, nested dataclasses (results only) and
``FileStorage`` (a file of a form). A ``bool`` query value may be empty
(``?thumb`` means true); ``1``/``true``/``yes``/``on`` and
``0``/``false``/``no``/``off`` are accepted in any case.
"""

import functools
import types
from collections.abc import Callable, Mapping
from dataclasses import MISSING, Field, dataclass, field, fields, is_dataclass
from enum import Enum
from http import HTTPStatus
from typing import Any, TypeVar, Union, cast, get_args, get_origin, get_type_hints

import flask_login
from flask import Response, current_app, jsonify, request
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import Forbidden

from epiframe.web.extensions import Level

API_PREFIX = "/api/"
DECLARATION = "api_endpoint"  # attribute of a declared view
DESCRIPTION = "description"  # field metadata key
UNIONS = (Union, types.UnionType)
TRUE = frozenset({"", "1", "true", "yes", "on"})
FALSE = frozenset({"0", "false", "no", "off"})

T = TypeVar("T")
View = Callable[..., Any]
V = TypeVar("V", bound=View)
Converter = Callable[[Any, str], Any]


def login_required(view: V) -> V:
    """``flask_login.login_required`` (untyped) for typed views."""
    return cast(V, flask_login.login_required(view))


def user_level() -> Level:
    """The level of the user of the request; without users (no login) anyone
    may do anything, as before the levels."""
    if current_app.config.get("LOGIN_DISABLED"):
        return Level.ADMIN
    user = flask_login.current_user
    if not user.is_authenticated:
        return Level.VIEWER  # not reached behind login_required
    return cast(Level, user.level)


def allowed(level: Level) -> bool:
    """The user of the request has ``level``."""
    return user_level() >= level


def forbidden_text(level: Level) -> str:
    return f"Forbidden: this needs the {level.text} level"


class LevelForbidden(Forbidden):
    """A WebUI page the user's level doesn't allow (the WebUI shows its page)."""

    def __init__(self, level: Level) -> None:
        super().__init__(forbidden_text(level))
        self.level = level


def check_level(level: Level) -> Any:
    """``None`` when the user has ``level``, else the ``403`` answer (JSON for
    the REST API, the error page for WebUI pages)."""
    if allowed(level):
        return None
    if request.path.startswith(API_PREFIX):
        return error_response(forbidden_text(level), HTTPStatus.FORBIDDEN)
    raise LevelForbidden(level)


def level_required(level: Level) -> Callable[[V], V]:
    """The login of a user with ``level`` for a view (``403`` for a lower one)."""

    def decorate(view: V) -> V:
        @functools.wraps(view)
        def checked(*arguments: Any, **keywords: Any) -> Any:
            refused = check_level(level)
            return view(*arguments, **keywords) if refused is None else refused

        return login_required(cast(V, checked))

    return decorate


def doc(description: str) -> dict[str, str]:
    """Field metadata with the description of a parameter or result field."""
    return {DESCRIPTION: description}


class ApiError(Exception):
    """A request the endpoint can't serve: ``{"error": message}`` with ``status``
    (and ``errors``: a message for each wrong value by its name)."""

    def __init__(
        self,
        message: str,
        status: int = HTTPStatus.BAD_REQUEST,
        errors: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.errors = errors


@dataclass(frozen=True)
class Error:
    """The answer to a failed request."""

    error: str = field(metadata=doc("What went wrong"))
    errors: dict[str, str] = field(
        default_factory=dict,
        metadata=doc("Only when several values are checked: a message by the name"),
    )


@dataclass(frozen=True)
class Done:
    """The answer to a request that was carried out."""

    status: str = field(metadata=doc("Always OK"))


DONE = Done("OK")


@dataclass(frozen=True)
class Endpoint:
    """The declaration of a REST API endpoint."""

    summary: str
    description: str = ""
    query: type[Any] | None = None
    path: type[Any] | None = None
    form: type[Any] | None = None
    response: type[Any] | None = None  # a dataclass answered as JSON
    media_type: str | None = None  # the type of other answers ("image/*")
    errors: tuple[int, ...] = ()  # documented error statuses
    public: bool = False  # answered without the login
    level: Level = Level.ADMIN  # what the user needs (not for public ones)
    changes: bool = False  # a GET that changes something (see epiframe.web.csrf)
    body: Any = None  # the type of a JSON object: dict[str, ...]


def api(  # noqa: PLR0913 (the fields of Endpoint)
    summary: str,
    *,
    description: str = "",
    query: type[Any] | None = None,
    path: type[Any] | None = None,
    form: type[Any] | None = None,
    response: type[Any] | None = None,
    media_type: str | None = None,
    errors: tuple[int, ...] = (),
    public: bool = False,
    level: Level = Level.ADMIN,
    changes: bool = False,
    body: Any = None,
) -> Callable[[View], View]:
    """Declare a REST API view (see the module documentation)."""
    endpoint = Endpoint(
        summary,
        description,
        query,
        path,
        form,
        response,
        media_type,
        errors,
        public,
        level,
        changes,
        body,
    )

    def decorate(view: View) -> View:
        @functools.wraps(view)
        def handle(*arguments: Any, **path_values: Any) -> Any:
            try:
                parsed = _arguments(endpoint, path_values)
                return _answer(view(*arguments, **parsed))
            except ApiError as error:
                return error_response(error.message, error.status, error.errors)

        setattr(handle, DECLARATION, endpoint)
        return handle if endpoint.public else level_required(endpoint.level)(handle)

    return decorate


def declaration(view: Any) -> Endpoint | None:
    """The declaration of ``view``, ``None`` if it isn't a REST API view."""
    found = getattr(view, DECLARATION, None)
    return found if isinstance(found, Endpoint) else None


def error_response(
    message: str, status: int, errors: Mapping[str, str] | None = None
) -> tuple[Response, int]:
    details = {"errors": errors} if errors else {}
    return jsonify(error=message, **details), status


def _answer(result: Any) -> Any:
    return jsonify(result) if is_dataclass(result) else result


def _form() -> dict[str, Any]:
    return request.form.to_dict() | request.files.to_dict()


def _arguments(endpoint: Endpoint, path_values: Mapping[str, Any]) -> dict[str, Any]:
    sources: dict[str, tuple[type[Any] | None, Callable[[], Mapping[str, Any]]]] = {
        "path": (endpoint.path, lambda: path_values),
        "query": (endpoint.query, lambda: request.args),
        "form": (endpoint.form, _form),
    }
    arguments = {
        name: parse(declared, values())
        for name, (declared, values) in sources.items()
        if declared is not None
    }
    return arguments | ({"body": _json_object(endpoint.body)} if endpoint.body else {})


def _json_object(hint: Any) -> dict[str, Any]:
    """The JSON object of the request body (``hint``: ``dict[str, X | Y...]``)."""
    values = request.get_json(force=True, silent=True)  # also without its type
    if not isinstance(values, dict):
        raise ApiError("The request body must be a JSON object")
    allowed_types = get_args(get_args(hint)[1])
    for name, value in values.items():
        if not isinstance(value, allowed_types):
            names = ", ".join(cls.__name__ for cls in allowed_types)
            raise ApiError(f"Wrong type of {name!r}, expected one of: {names}")
    return values


# ----------------------------------------------------------------------- parsing


def parse(cls: type[T], values: Mapping[str, Any]) -> T:
    """``cls`` (a dataclass) from the request ``values`` (strings or files).

    Raises :class:`ApiError` with a message for the user.
    """
    hints = get_type_hints(cls)
    arguments = {
        item.name: _value(item, hints[item.name], values)
        for item in fields(cast(Any, cls))
    }
    return cls(
        **{name: value for name, value in arguments.items() if value is not MISSING}
    )


def _value(item: Field[Any], hint: Any, values: Mapping[str, Any]) -> Any:
    if item.name in values:
        return converter(hint)(values[item.name], item.name)
    if required(item):
        raise ApiError(f"Missing parameter {item.name!r}")
    return MISSING


def required(item: Field[Any]) -> bool:
    return item.default is MISSING and item.default_factory is MISSING


def without_none(hint: Any) -> Any:
    """``X`` of ``X | None``."""
    (inner,) = (argument for argument in get_args(hint) if argument is not type(None))
    return inner


def is_enum(hint: Any) -> bool:
    return isinstance(hint, type) and issubclass(hint, Enum)


def converter(hint: Any) -> Converter:
    """The function converting a request value to ``hint``."""
    origin = get_origin(hint)
    if origin in UNIONS:
        return converter(without_none(hint))
    if origin is list:
        return functools.partial(_items, converter(get_args(hint)[0]))
    if is_enum(hint):
        return functools.partial(_choice, hint)
    return SCALARS[hint]


def split(text: str) -> list[str]:
    return [item.strip() for item in text.split(",") if item.strip()]


def _items(convert: Converter, text: str, name: str) -> list[Any]:
    return [convert(item, name) for item in split(text)]


def _choice(cls: type[Enum], text: str, name: str) -> Enum:
    try:
        return cls(text)
    except ValueError:
        choices = ", ".join(str(member.value) for member in cls)
        raise ApiError(f"Wrong {name} {text!r}, use one of: {choices}") from None


def _number(cls: type[T]) -> Converter:
    def convert(text: str, name: str) -> T:
        try:
            return cls(text)  # type: ignore[call-arg]
        except ValueError:
            raise ApiError(f"Wrong {name} {text!r}, expected {cls.__name__}") from None

    return convert


def _bool(text: str, name: str) -> bool:
    value = text.lower()
    if value not in TRUE | FALSE:
        raise ApiError(f"Wrong {name} {text!r}, expected true or false")
    return value in TRUE


def _str(text: str, name: str) -> str:
    return text


def _file(value: Any, name: str) -> FileStorage:
    if not isinstance(value, FileStorage):
        raise ApiError(f"{name!r} must be a file")
    return value


SCALARS: dict[Any, Converter] = {
    str: _str,
    int: _number(int),
    float: _number(float),
    bool: _bool,
    FileStorage: _file,
}
