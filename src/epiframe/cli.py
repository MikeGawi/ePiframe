"""The ``epiframe`` command (also ``python -m epiframe``).

Without a command it changes the photo now. The service runs ``epiframe
prepare`` for every change and shows the prepared photo itself. The other
commands test or set up parts of the frame, convert files and run the service;
``epiframe <command> --help`` describes each.
"""

import argparse
import os
import time
from collections.abc import Callable, Sequence
from functools import partial

from epiframe.backup import BackupError
from epiframe.backup.console import BackupConsole
from epiframe.bot.console import TelegramTest
from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.config.manager import ConfigManager
from epiframe.config.paths import caller_path
from epiframe.config.property import ConfigError
from epiframe.core.logs import format_duration, get_logger, setup_logging
from epiframe.diagnostics import bundle, doctor
from epiframe.diagnostics.doctor import Doctor
from epiframe.diagnostics.frame import panel_text
from epiframe.display.base import DisplayError
from epiframe.display.controller import DisplayController, StateFile
from epiframe.notify.console import WebhookTest
from epiframe.plugins.manager import PluginManager
from epiframe.processing.imagemagick import ImageMagick
from epiframe.service import daemon
from epiframe.service.daemon import PARTS
from epiframe.service.status_console import StatusConsole
from epiframe.sources.drive_setup_console import ConsoleSetup
from epiframe.update import UpdateError
from epiframe.update.busy import busy_icon
from epiframe.update.commands import FileCommands
from epiframe.update.flow import Mode, PhotoUpdate
from epiframe.update.lock import update_lock
from epiframe.update.pipeline import Pipeline
from epiframe.update.prefetch import run_prefetch
from epiframe.update.preview import targets, write_previews
from epiframe.update.sources import BACKGROUND_INDEX_ENV, run_indexing
from epiframe.users.console import USERS_ACTIONS_TAG, UsersConsole
from epiframe.users.store import Users
from epiframe.version import VERSION
from epiframe.weather.console import WeatherTest
from epiframe.web.app import serve_test
from epiframe.web.console import WebTest
from epiframe.web.drive_setup_server import SetupServer

DESCRIPTION = "ePiframe - e-Paper Raspberry Pi Photo Frame"
INTERRUPTED = 130  # exit code after Ctrl+C (128 + SIGINT)

log = get_logger()

Handler = Callable[[argparse.Namespace], int]
Tool = Callable[[ConfigManager], int]
Action = Callable[[argparse.Namespace, ConfigManager, PluginManager], None]


# ------------------------------------------------------------ configuration


def load_config() -> ConfigManager:
    """Load the configuration (the log file is known then)."""
    try:
        config = ConfigManager(paths.CONFIG_FILE, paths.CONFIG_FILE_DEFAULT)
    except Exception as error:
        raise ConfigError(
            f"Error loading {paths.CONFIG_FILE} configuration file! {error}"
        ) from error
    setup_logging(config.get("log_files"))
    return config


def verify_config(config: ConfigManager) -> PluginManager:
    """Verify the configuration and the plugins' ones; return the plugins."""
    log.info("Verifying configuration...")
    obsolete = config.get_obsolete()
    if obsolete:
        log.warning(
            f"Warning! Obsolete configuration entries removed: {', '.join(obsolete)}"
        )
    try:
        warnings = config.check()
    except ConfigError as error:
        raise ConfigError(f"Error verifying configuration file! {error}") from error
    for warning in warnings:
        log.warning(f"Warning verifying configuration file! {warning}")
    plugins = PluginManager(paths.PLUGINS_DIR, config)
    for plugin in plugins.enabled():
        _verify_plugin(plugin.name, plugin.config)
    log.info("OK!")
    return plugins


def _verify_plugin(name: str, config: ConfigBase) -> None:
    what = f"configuration file for '{name}' plugin!"
    try:
        warnings = config.check()
    except ConfigError as error:
        raise ConfigError(f"Error verifying {what} {error}") from error
    for warning in warnings:
        log.warning(f"Warning verifying {what} {warning}")


# ----------------------------------------------------------------- commands


def run_tool(tool: Tool, arguments: argparse.Namespace) -> int:
    """A setup or test tool: the configuration is not verified (it may be
    incomplete until the tool fills it in)."""
    return tool(load_config())


def manage_users(config: ConfigManager) -> int:
    log.info(USERS_ACTIONS_TAG + "Starting users management module...")
    users = Users(paths.USERS_DB_FILE)
    log.info(USERS_ACTIONS_TAG + "Success!")
    return UsersConsole(users).run()


def setup_drive(arguments: argparse.Namespace) -> int:
    """The console setup, or with ``--web`` the temporary setup server."""
    config = load_config()
    if arguments.web:
        return SetupServer(config).run()
    return ConsoleSetup(config).run()


def web_test(config: ConfigManager) -> int:
    login_needed = Users(paths.USERS_DB_FILE).login_needed()
    return WebTest(config, serve_test).run(login_needed)


TOOLS: dict[str, tuple[Tool, str]] = {
    "users": (manage_users, "manage the WebUI users"),
    "test-telegram": (
        lambda config: TelegramTest(config).run(),
        "test the Telegram bot token and show the chat ids",
    ),
    "test-webhook": (
        lambda config: WebhookTest(config).run(),
        "send a test notification to the webhook",
    ),
    "test-weather": (
        lambda config: WeatherTest(config).run(),
        "test the OpenWeather API key and coordinates",
    ),
    "test-web": (web_test, "check the WebUI address and port, then serve the WebUI"),
    "doctor": (
        lambda config: Doctor(config).run(),
        "check the frame (display, photos, network, power, service) and show how"
        " to fix the problems",
    ),
}


def support_bundle(arguments: argparse.Namespace) -> int:
    """The support bundle (the configuration needn't be valid: it is checked)."""
    config = load_config()
    plugins = PluginManager(paths.PLUGINS_DIR, config).plugins
    log.info("Checking the frame...")
    data = bundle.build(config, plugins, doctor.run(config))
    target = bundle.save(data, arguments.file or caller_path(bundle.file_name()))
    log.info(f"Support bundle saved to {target}")
    log.info("Look through it, then attach it to the GitHub issue.")
    return 0


def backup(arguments: argparse.Namespace) -> int:
    """A backup of the frame (the configuration needn't be valid)."""
    console = BackupConsole(load_config())
    return console.backup(arguments.file, arguments.logins, arguments.password)


def restore(arguments: argparse.Namespace) -> int:
    console = BackupConsole(load_config())
    if arguments.extract:
        return console.extract(arguments.file, arguments.extract)
    return console.restore(arguments.file, arguments.check, arguments.yes)


def panel(arguments: argparse.Namespace) -> int:
    """Show the refreshes of the e-Paper panel, or count them from zero."""
    config = load_config()
    if arguments.new:
        DisplayController(lambda: config).reset_counters()
    log.info(panel_text(StateFile(paths.DISPLAY_STATE_FILE).read()))
    return 0


def check_config(arguments: argparse.Namespace) -> int:
    verify_config(load_config())
    return 0


def run_service(arguments: argparse.Namespace) -> int:
    return daemon.run(arguments.part)


def pipeline(config: ConfigManager, plugins: PluginManager) -> Pipeline:
    return Pipeline(config, plugins, ImageMagick(config.get("convert_bin_path")))


def update(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    mode = Mode.SHOW
    if arguments.command == "test":
        mode = Mode.NO_SKIP if arguments.no_skip else Mode.PREPARE
    photo_update = PhotoUpdate(config, plugins, pipeline(config, plugins), mode)
    if mode is not Mode.SHOW:
        photo_update.run()
        return
    with busy_icon(config):
        photo_update.run()


# the flags of ``prepare`` that make another picture than the next photo
INSTEAD: dict[str, Callable[[FileCommands], None]] = {
    "again": lambda commands: commands.test_convert(),
    "calibrate": lambda commands: commands.calibrate(),
    "pattern": lambda commands: commands.test_pattern(),
    "welcome": lambda commands: commands.welcome(),
    "overlays": lambda commands: commands.overlays(),
    "temporary": lambda commands: commands.temporary(),
}


def prepare(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    """The photo change of the service, without showing the photo."""
    instead = next((name for name in INSTEAD if getattr(arguments, name)), None)
    if instead:
        INSTEAD[instead](FileCommands(pipeline(config, plugins)))
        return
    if arguments.previous:
        PhotoUpdate(config, plugins, pipeline(config, plugins), Mode.PREPARE).previous()
        return
    # run by the service: its background indexing does the full scans
    deferred = os.environ.get(BACKGROUND_INDEX_ENV) == "1"
    PhotoUpdate(
        config,
        plugins,
        pipeline(config, plugins),
        Mode.PREPARE,
        defer_full_scans=deferred,
    ).run()


def index(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    """The background indexing of the service: the due full scans."""
    run_indexing(config, plugins)


def prefetch(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    """The background prefetch of the service: the next photos fetched ahead."""
    run_prefetch(config, plugins)


def frame_command(action: Action, locked: bool, arguments: argparse.Namespace) -> int:
    """A command working on the frame: the configuration must be valid."""
    start = time.monotonic()
    config = load_config()
    plugins = verify_config(config)
    if locked:
        with update_lock(config.get("pid_file")):
            action(arguments, config, plugins)
    else:
        action(arguments, config, plugins)
    log.info(f"Done in {format_duration(time.monotonic() - start)}")
    return 0


def file_command(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    commands = FileCommands(pipeline(config, plugins))
    match arguments.command:
        case "test-convert":
            commands.test_convert(arguments.file)
        case "test-display":
            commands.test_display(arguments.file)
        case "redisplay":
            with busy_icon(config):
                commands.redisplay()
        case _:
            target = commands.convert(arguments.source, arguments.target)
            log.info(f"Converted to {target}")


def preview(
    arguments: argparse.Namespace, config: ConfigManager, plugins: PluginManager
) -> None:
    """The previews of the photo with its overlays for other displays."""
    if arguments.list:
        log.info("\n".join(f"{one.key:32} {one.label}" for one in targets()))
        return
    written = write_previews(
        config,
        plugins,
        arguments.folder,
        arguments.display or [],
        only=arguments.plugin,
        sample=arguments.sample,
    )
    for file, problems in written:
        log.info(f"Preview: {file}")
        _left_out(problems)


def _left_out(problems: list[str]) -> None:
    for problem in problems:
        log.info(f"  tile left out: {problem}")


# ------------------------------------------------------------------- parser


def _frame_parsers(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    test = commands.add_parser(
        "test", help="run the whole chain: get and convert a photo, don't show it"
    )
    test.add_argument(
        "--no-skip",
        action="store_true",
        help="keep the current photo (don't mark it shown, no display time multiplier)",
    )
    test.set_defaults(handler=partial(frame_command, update, True))
    service_update = commands.add_parser(
        "prepare",
        help="get and convert the next photo, don't show it (the service runs it "
        "and shows the photo)",
    )
    instead = service_update.add_mutually_exclusive_group()
    instead.add_argument(
        "--again",
        action="store_true",
        help="convert the original photo again instead (e.g. a new one uploaded)",
    )
    instead.add_argument(
        "--previous",
        action="store_true",
        help="get and convert the photo shown before instead (each time one "
        "further back)",
    )
    instead.add_argument(
        "--calibrate",
        action="store_true",
        help="make the pattern of the display safe area (safe_margin_* settings) "
        "instead",
    )
    instead.add_argument(
        "--pattern",
        action="store_true",
        help="make the test pattern of the display (its size and colors) instead",
    )
    instead.add_argument(
        "--welcome",
        action="store_true",
        help="make the welcome screen (the address of the WebUI) instead",
    )
    instead.add_argument(
        "--overlays",
        action="store_true",
        help="put the overlays (plugins, weather) on the converted photo again "
        "instead, without a new conversion",
    )
    instead.add_argument(
        "--temporary",
        action="store_true",
        help="make the picture of the temporary content (a message, an image from "
        "an address) instead",
    )
    service_update.set_defaults(handler=partial(frame_command, prepare, True))
    shown = commands.add_parser(
        "preview",
        help="draw the photo with the plugins, the tiles and the stamps for other "
        "displays into PNG files (nothing is shown or saved)",
        description="The photo is converted as the frame converts it, with the "
        "display settings of each display put over the configuration; the colors "
        "are those of the panel. Without --display: the frame and one display of "
        "each kind (see --list).",
    )
    shown.add_argument(
        "folder",
        nargs="?",
        default=".",
        type=caller_path,
        metavar="FOLDER",
        help="where to write the files (default: the current folder)",
    )
    shown.add_argument(
        "--display",
        action="append",
        metavar="KEY",
        help="a display of --list (can be given many times)",
    )
    shown.add_argument(
        "--plugin",
        metavar="FOLDER",
        help="only this plugin (its folder): the other plugins and the stamps left out",
    )
    shown.add_argument(
        "--sample",
        action="store_true",
        help="a sample photo instead of the photo of the frame",
    )
    shown.add_argument("--list", action="store_true", help="list the displays")
    # works on copies in a temporary folder: no PID file
    shown.set_defaults(handler=partial(frame_command, preview, False))
    # not a photo change (no PID file): never stopped by one
    commands.add_parser(
        "index",
        help="do the due full scans of the photo sources (the service runs it in "
        "the background)",
        description="Full scans of the local folder and full listings of Google "
        "Drive take minutes for big libraries; the service runs them at a low "
        "priority, photo changes use the photos indexed so far.",
    ).set_defaults(handler=partial(frame_command, index, False))
    commands.add_parser(
        "prefetch",
        help="fetch the next photos ahead (the service runs it in the background)",
        description="The next photos are picked and their files (Google Drive, "
        "plugins) fetched into cache_path, prefetch_photos of them, so the photo "
        "changes go on without the internet.",
    ).set_defaults(handler=partial(frame_command, prefetch, False))
    for name, help_text in (
        ("test-convert", "convert FILE (default: the original photo) for the display"),
        ("test-display", "show FILE (default: the converted photo) on the display"),
    ):
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("file", nargs="?", type=caller_path, metavar="FILE")
        parser.set_defaults(handler=partial(frame_command, file_command, True))
    commands.add_parser(
        "redisplay", help="convert and show the original photo again"
    ).set_defaults(handler=partial(frame_command, file_command, True))
    convert = commands.add_parser(
        "convert",
        help="convert SOURCE to a BMP file for the display (photos converted in "
        "advance, see the 'convert' setting)",
    )
    convert.add_argument("source", type=caller_path, metavar="SOURCE")
    convert.add_argument(
        "target",
        type=caller_path,
        metavar="TARGET",
        help="file or folder (SOURCE name)",
    )
    # works on any files: not an update of the frame, no PID file
    convert.set_defaults(handler=partial(frame_command, file_command, False))


def _backup_parsers(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    made = commands.add_parser(
        "backup",
        help="save the settings, the plugins with their settings, their order and"
        " the tiles in one file",
        description="The settings hold your tokens and passwords: keep the file"
        " private or give it a password.",
    )
    made.add_argument(
        "file",
        nargs="?",
        type=caller_path,
        metavar="FILE",
        help="where to save it (default: epiframe-backup-<time>.zip in the current"
        " folder)",
    )
    made.add_argument(
        "--logins",
        action="store_true",
        help="also the WebUI users, the Google Drive key and the logins of plugins",
    )
    made.add_argument(
        "--password",
        action="store_true",
        help="ask for a password and encrypt the file with it",
    )
    made.set_defaults(handler=backup)
    restored = commands.add_parser(
        "restore",
        help="check a backup, show what would change and restore it",
        description="What the frame has now is saved first; missing plugins are"
        " installed from the catalog.",
    )
    restored.add_argument("file", type=caller_path, metavar="FILE")
    how = restored.add_mutually_exclusive_group()
    how.add_argument(
        "--check", action="store_true", help="only check it, change nothing"
    )
    how.add_argument("--yes", action="store_true", help="restore without asking")
    how.add_argument(
        "--extract",
        type=caller_path,
        metavar="FOLDER",
        help="only unpack it into a new FOLDER to look into, e.g. an encrypted one"
        " (the files aren't encrypted there: delete them afterwards)",
    )
    restored.set_defaults(handler=restore)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="epiframe",
        description=f"{DESCRIPTION}. Without a command: change the photo now.",
    )
    parser.add_argument("--version", action="version", version=f"ePiframe {VERSION}")
    parser.set_defaults(handler=partial(frame_command, update, True))
    commands = parser.add_subparsers(
        dest="command", title="commands", metavar="[COMMAND]"
    )
    commands.add_parser("check-config", help="verify the configuration").set_defaults(
        handler=check_config
    )
    _frame_parsers(commands)
    drive = commands.add_parser(
        "setup-drive",
        help="set up the Google Drive source (service account)",
        description="Shows the steps, stores the service account key, checks the"
        " access to the photo folders and saves the configuration.",
    )
    drive.add_argument(
        "--web",
        action="store_true",
        help="do it in a browser on another computer (the key file is uploaded"
        " there): a temporary server with a one-time link, stops after saving or"
        " in 15 minutes",
    )
    drive.set_defaults(handler=setup_drive)
    commands.add_parser(
        "status",
        help="show the status of the frame (as the WebUI status bar) and a new"
        " ePiframe version",
    ).set_defaults(handler=lambda arguments: StatusConsole().run())
    support = commands.add_parser(
        "support-bundle",
        help="save a ZIP file to attach to a GitHub issue: diagnostics, system,"
        " configuration without secrets, logs",
    )
    support.add_argument(
        "file",
        nargs="?",
        type=caller_path,
        metavar="FILE",
        help="where to save it (default: epiframe-support-<time>.zip in the"
        " current folder)",
    )
    support.set_defaults(handler=support_bundle)
    _backup_parsers(commands)
    refreshes = commands.add_parser(
        "panel", help="show how many times the e-Paper panel was refreshed"
    )
    refreshes.add_argument(
        "--new", action="store_true", help="a new panel: count from zero"
    )
    refreshes.set_defaults(handler=panel)
    for name, (tool, help_text) in TOOLS.items():
        commands.add_parser(name, help=help_text).set_defaults(
            handler=partial(run_tool, tool)
        )
    service = commands.add_parser(
        "service",
        help="run the service: photo changes, WebUI, Telegram bot",
        description="Runs in the foreground until Ctrl+C or SIGTERM; as a system "
        "service it is controlled with systemctl (start, stop, restart, status).",
    )
    service.add_argument(
        "part",
        nargs="?",
        choices=[part for part in PARTS if part],
        help="run only the WebUI or the Telegram bot (it must be enabled in the "
        "configuration); photos then change only on request",
    )
    service.set_defaults(handler=run_service)
    return parser


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command in ``arguments`` (default: the command line)."""
    namespace = build_parser().parse_args(arguments)
    setup_logging()  # the console until the configuration is loaded
    handler: Handler = namespace.handler
    try:
        return handler(namespace)
    except (ConfigError, UpdateError, DisplayError, BackupError) as error:
        log.error(str(error))
    except KeyboardInterrupt:
        return INTERRUPTED
    except Exception as error:
        log.exception(f"Error! {error!r}")
    return 1
