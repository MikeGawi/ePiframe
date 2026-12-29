"""The REST API of ePiframe (``/api/...``); the WebUI pages use it too."""

from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

from flask import Response, current_app, jsonify, send_file
from werkzeug.datastructures import FileStorage

from epiframe.core.audit import audit
from epiframe.core.media_types import EXTENSION_TO_TYPE, EXTENSIONS
from epiframe.diagnostics import bundle, doctor
from epiframe.diagnostics.model import Report
from epiframe.service.commands import (
    BUSY,
    Command,
    InvalidArgument,
    MissingArgument,
    Refused,
    run_by,
)
from epiframe.service.frame import Frame
from epiframe.service.temporary_commands import (
    BAD_TIME,
    is_time,
    layout_of,
    show_image,
    show_message,
    until_of,
)
from epiframe.stats.charts import Chart, StatsQuery, chart_data, metric_names
from epiframe.stats.store import MetricsStore
from epiframe.uploads.queue import Added, Options
from epiframe.version import VERSION
from epiframe.web import settings_endpoints
from epiframe.web.actor import current_name, who
from epiframe.web.api import DONE, ApiError, Done, allowed, api, doc, forbidden_text
from epiframe.web.context import context
from epiframe.web.extensions import Level, Route
from epiframe.web.openapi import document
from epiframe.web.status import Status, read_status

BAD_REQUEST = HTTPStatus.BAD_REQUEST
CONFLICT = HTTPStatus.CONFLICT
FORBIDDEN = HTTPStatus.FORBIDDEN
BUSY_ERROR = BUSY  # one text for the refused uploads and commands
NOT_FOUND = HTTPStatus.NOT_FOUND
OFF_ON = ("0", "1")

# ------------------------------------------------------------------------ photos


@dataclass(frozen=True)
class ImageQuery:
    thumb: bool = field(default=False, metadata=doc("The thumbnail of the photo"))
    original: bool = field(
        default=False, metadata=doc("The original photo instead of the displayed one")
    )


def image_file(frame: Frame, query: ImageQuery) -> Path | None:
    if query.original and not query.thumb:
        return frame.original_file()
    prefix = "thumb_" if query.thumb else ""
    name = "photo_download_name" if query.original else "photo_convert_filename"
    return frame.file(prefix + name)


@api(
    "Photo",
    description="The displayed photo (default) or the original one.",
    query=ImageQuery,
    media_type="image/*",
    errors=(NOT_FOUND,),
    level=Level.VIEWER,
)
def get_image(query: ImageQuery) -> Response:
    path = image_file(context().frame, query)
    if path is None:
        raise ApiError("No photo!", NOT_FOUND)
    mimetype = EXTENSION_TO_TYPE.get(path.suffix[1:].lower())
    # Flask would take a relative path from its root path, not from the cwd
    return send_file(path.absolute(), mimetype=mimetype)


UPLOAD_TIME_DOC = (
    "How long it stays: 30m, 2h, 1d, or until a time, e.g. 18:00; empty: the usual"
    " time of a photo change"
)


@dataclass(frozen=True)
class UploadForm:
    file: FileStorage = field(metadata=doc("The photo"))
    time: str = field(default="", metadata=doc(UPLOAD_TIME_DOC))
    keep: bool = field(
        default=False,
        metadata=doc("Also keep it in the library (the Uploads folder of local_path)"),
    )
    caption: str = field(
        default="", metadata=doc("The caption of the photo info (and the hot word)")
    )


@dataclass(frozen=True)
class Uploaded:
    status: str = field(metadata=doc("Always OK"))
    position: int = field(
        metadata=doc("Its place in the queue of the uploads (1: the next one)")
    )
    now: bool = field(
        metadata=doc("Shown now (no uploaded photo on the frame and none waits)")
    )


def upload_options(time: str, keep: bool, caption: str) -> Options:
    """The options of an upload of the WebUI or the API (a wrong time: 400)."""
    time = time.strip()
    if time and not is_time(time):
        raise ApiError(BAD_TIME.format(time))
    return Options(time, keep, " ".join(caption.split()))


def _extension(file: FileStorage) -> str:
    """The extension of the photo ``file`` (an unknown one: 400)."""
    extension = Path(file.filename or "").suffix[1:].lower()
    if extension not in EXTENSIONS:
        raise ApiError(f"Unknown file type {file.filename!r}!")
    return extension


def save_upload(frame: Frame, files: list[FileStorage], options: Options) -> Added:
    """Put the uploaded photos ``files`` into the queue of the uploads (the first
    one is shown now when no upload is on the frame and none waits); return
    where the last one is."""
    extensions = [_extension(file) for file in files]  # all checked first
    added = Added(0, at_once=False)
    for file, extension in zip(files, extensions, strict=True):
        added = frame.upload(file.read(), extension, options, sender=current_name())
        audit(who(), f"photo {file.filename!r} uploaded")
    return added


@api(
    "Upload photo",
    description="Puts the photo into the queue of the uploaded photos (with the"
    " bot and the WebUI): shown now when no uploaded photo is on the frame and"
    " none waits, else after them, each at a photo change.",
    form=UploadForm,
    response=Uploaded,
    errors=(BAD_REQUEST,),
    level=Level.CONTROL,
)
def upload_photo(form: UploadForm) -> Uploaded:
    options = upload_options(form.time, form.keep, form.caption)
    added = save_upload(context().frame, [form.file], options)
    return Uploaded(DONE.status, added.position, added.at_once)


# ------------------------------------------------------------------------ status


@api(
    "Status",
    description="Status of the frame and the system.",
    response=Status,
    level=Level.VIEWER,
)
def get_status() -> Status:
    return read_status(context().frame)


@api(
    "Statistics",
    description="Chart data of the metrics gathered by the service (`show_stats`)."
    " Samples every 10 seconds are kept for a day, averages for 10 minutes for a"
    " week, for hours for a month and for days for a year.",
    query=StatsQuery,
    response=Chart,
    errors=(BAD_REQUEST,),
    level=Level.VIEWER,
)
def get_stats(query: StatsQuery) -> Chart:
    try:
        names = metric_names(query.metrics)
    except ValueError as error:
        raise ApiError(str(error)) from None
    frame = context().frame
    series = MetricsStore(frame.stats_file).series(query.period, names)
    return chart_data(series, query.period, frame.metric)


def diagnose(frame: Frame) -> Report:
    """The checks of ``epiframe doctor`` with the current configuration."""
    frame.refresh()
    return doctor.run(frame.config)


@api(
    "Diagnostics",
    description="Checks the display, the photo sources, the network, the power"
    " supply and the service, as `epiframe doctor` (takes a few seconds), with"
    " a hint for every problem.",
    response=Report,
)
def get_diagnostics() -> Report:
    return diagnose(context().frame)


@api(
    "Support bundle",
    description="A ZIP file to attach to a GitHub issue: the diagnostics, the"
    " system, the configuration without secrets and the logs of the last days"
    " (takes a few seconds).",
    media_type="application/zip",
)
def get_support_bundle() -> Response:
    frame = context().frame
    report = diagnose(frame)
    data = bundle.build(frame.config, frame.plugins.plugins, report)
    response = Response(data, mimetype="application/zip")
    name = bundle.file_name(report.time)
    response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


def log_text(frame: Frame) -> str:
    path = Path(frame.config.get("log_files"))
    return path.read_text(errors="replace") if path.is_file() else ""


@api("Log", description="The log of the current day.", media_type="text/plain")
def get_log() -> Response:
    return Response(log_text(context().frame), mimetype="text/plain")


# ----------------------------------------------------------------------- control


@dataclass(frozen=True)
class ActionPath:
    action: str = field(
        metadata=doc(
            "next (photo), longer (show it longer), restart (the service), reboot,"
            " poweroff or an action of a plugin: the commands with api true in"
            " get_commands"
        )
    )


@dataclass(frozen=True)
class ActionQuery:
    argument: str = field(
        default="",
        metadata=doc(
            "The argument of a command that takes one (argument in get_commands),"
            " e.g. 2 for longer (times)"
        ),
    )


def run_action(name: str, argument: str = "") -> None:
    command = context().frame.commands.get(name)
    if command is None or not command.api:
        raise ApiError(f"Unknown action {name!r}!")
    if not allowed(command.level):
        raise ApiError(forbidden_text(command.level), FORBIDDEN)
    try:
        run_by(command, argument, who())
    except Refused as refused:
        raise refused_error(refused) from refused


def refused_error(refused: Refused, parameter: str = "argument") -> ApiError:
    """400 for a missing or wrong argument, 409 when the frame can't run it now."""
    if isinstance(refused, MissingArgument):
        return ApiError(f"Missing parameter {parameter!r}")
    if isinstance(refused, InvalidArgument):
        return ApiError(refused.message)
    return ApiError(refused.message, CONFLICT)


@api(
    "Action",
    description="Runs the action at once, **without confirmation**. Refused"
    " (409) when it can't run now, e.g. next while the frame changes the photo;"
    " 403 when the user's level is lower than the command's (level in"
    " get_commands).",
    path=ActionPath,
    query=ActionQuery,
    response=Done,
    errors=(BAD_REQUEST, FORBIDDEN, CONFLICT),
    level=Level.VIEWER,
    changes=True,
)
def action(path: ActionPath, query: ActionQuery) -> Done:
    run_action(path.action, query.argument)
    return DONE


@dataclass(frozen=True)
class CommandInfo:
    name: str = field(metadata=doc("The name, e.g. next"))
    description: str = field(metadata=doc("What it does"))
    level: str = field(
        metadata=doc(
            "What it needs: viewer, control (changes the photo) or admin"
            " (restarts, reboots or powers off)"
        )
    )
    argument: str = field(metadata=doc("The name of its argument; empty: none"))
    api: bool = field(metadata=doc("Run by /api/action=<name>"))
    bot: bool = field(metadata=doc("A command of the Telegram bot"))
    button: bool = field(metadata=doc("A button on the WebUI Tools page"))
    plugin: str = field(metadata=doc("The plugin that added it; empty: ePiframe"))


@dataclass(frozen=True)
class CommandList:
    commands: list[CommandInfo] = field(metadata=doc("In the order of the WebUI"))


def command_info(command: Command) -> CommandInfo:
    return CommandInfo(
        name=command.name,
        description=command.description,
        level=command.level.text,
        argument=command.argument.name if command.argument else "",
        api=command.api,
        bot=command.bot,
        button=command.button is not None,
        plugin=command.plugin,
    )


@api(
    "Commands",
    description="The commands of the frame and of its plugins, with where they"
    " can be run.",
    response=CommandList,
    level=Level.VIEWER,
)
def get_commands() -> CommandList:
    return CommandList([command_info(c) for c in context().frame.commands])


@dataclass(frozen=True)
class PowerState:
    state: str = field(metadata=doc("1: on, 0: off or unknown"))


@api(
    "Display power state",
    description="Power of an HDMI display.",
    response=PowerState,
    level=Level.VIEWER,
)
def display_power_state() -> PowerState:
    return PowerState(OFF_ON[bool(context().frame.hdmi.state())])


@dataclass(frozen=True)
class PowerPath:
    power: bool = field(metadata=doc("on/1/true or off/0/false"))


@api(
    "Display power",
    description="Turns an HDMI display on or off.",
    path=PowerPath,
    response=Done,
    errors=(BAD_REQUEST,),
    level=Level.CONTROL,
    changes=True,
)
def display_power(path: PowerPath) -> Done:
    audit(who(), f"display power {OFF_ON[path.power]}")
    context().frame.hdmi.set(path.power)
    return DONE


# ------------------------------------------------------------ temporary content

TIME_DOC = (
    "How long: 30m, 2h, 1d, or until a time, e.g. 18:00; empty: {} minutes (setting)"
)


@dataclass(frozen=True)
class MessageQuery:
    text: str = field(
        metadata=doc("The message, at most 200 characters (emoji are left out)")
    )
    time: str = field(default="", metadata=doc(TIME_DOC.format("message_minutes")))
    layout: str = field(
        default="",
        metadata=doc(
            "screen (the whole display) or strip (at the bottom of the photo);"
            " empty: message_layout (setting)"
        ),
    )


@api(
    "Show message",
    description="Shows the text on the frame instead of the photo for a time; the"
    " scheduled photo changes wait, then the same photo comes back. resume or next"
    " ends it earlier. Refused (409) out of the working hours when allow_triggers"
    " is off.",
    query=MessageQuery,
    response=Done,
    errors=(BAD_REQUEST, CONFLICT),
    level=Level.CONTROL,
    changes=True,
)
def show_message_endpoint(query: MessageQuery) -> Done:
    now = datetime.now().astimezone()
    audit(who(), f"message {query.text!r}")
    try:
        until = until_of(query.time, now)
        show_message(context().frame, query.text, until, layout_of(query.layout))
    except Refused as refused:
        raise refused_error(refused, "text") from refused
    return DONE


@dataclass(frozen=True)
class ImageAddressQuery:
    url: str = field(
        metadata=doc(
            "The http(s) address of a JPEG, PNG, GIF, WebP or BMP image (at most"
            " 10 MB, downloaded within 15 s), e.g. a camera snapshot"
        )
    )
    time: str = field(default="", metadata=doc(TIME_DOC.format("image_minutes")))


@api(
    "Show image",
    description="Downloads the image and shows it on the whole frame instead of"
    " the photo for a time; the scheduled photo changes wait, then the same photo"
    " comes back. resume or next ends it earlier. 400 when the image can't be"
    " downloaded or isn't one; 409 out of the working hours when allow_triggers"
    " is off.",
    query=ImageAddressQuery,
    response=Done,
    errors=(BAD_REQUEST, CONFLICT),
    level=Level.CONTROL,
    changes=True,
)
def show_image_endpoint(query: ImageAddressQuery) -> Done:
    now = datetime.now().astimezone()
    audit(who(), f"image {query.url!r}")
    try:
        show_image(context().frame, query.url, until_of(query.time, now))
    except Refused as refused:
        raise refused_error(refused, "url") from refused
    return DONE


# ------------------------------------------------------------------ the document


@api(
    "OpenAPI document",
    description="This document (no API key needed).",
    media_type="application/json",
    public=True,
)
def openapi() -> Any:
    return jsonify(document(current_app, VERSION))


ROUTES = (
    Route("/api/get_image", get_image),
    Route("/api/get_status", get_status),
    Route("/api/get_stats", get_stats),
    Route("/api/get_log", get_log),
    Route("/api/get_diagnostics", get_diagnostics),
    Route("/api/get_support_bundle", get_support_bundle),
    Route("/api/upload_photo", upload_photo, ("POST",)),
    Route("/api/action=<action>", action),
    Route("/api/get_commands", get_commands),
    Route("/api/display_power=", display_power_state),
    Route("/api/display_power=<power>", display_power),
    Route("/api/show_message", show_message_endpoint),
    Route("/api/show_image", show_image_endpoint),
    *settings_endpoints.ROUTES,
    Route("/api/openapi.json", openapi),
)
