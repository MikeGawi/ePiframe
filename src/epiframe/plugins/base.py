"""Plugin API v2: the base class of ePiframe plugins.

A plugin is a folder in ``plugins/`` with ``_plugin.py`` defining ``class
Plugin(epiframe.plugins.base.Plugin)``, a ``config.cfg`` and its default
``default/config.default``. Python packages the plugin needs (other than
ePiframe's own) are listed in an optional ``requirements.txt`` there, installed
into the ePiframe venv with ``sudo ./install.sh --plugins`` (within the versions
of ``uv.lock``). Every hook is optional; ePiframe calls only the ones the plugin
overrides:

- :meth:`Plugin.settings` — the validated configuration entries;
- :meth:`Plugin.source_photos` / :meth:`Plugin.fetch_photo` — a photo source;
  :meth:`Plugin.source_changes` instead of ``source_photos`` for a big remote
  library (only the changes at the photo change, the whole listing in the
  background);
- :meth:`Plugin.preprocess_photo` / :meth:`Plugin.postprocess_photo` — editing
  the photo before / after the conversion for the display;
- :meth:`Plugin.extend_api` / :meth:`Plugin.add_action` /
  :meth:`Plugin.add_website` — REST API endpoints, WebUI tool buttons and WebUI
  pages with menu entries;
- :meth:`Plugin.tile_sizes` / :meth:`Plugin.draw_tile` — a tile in the grid on
  the photo (an overlay, placed on the *Tiles* page of the WebUI);
  :meth:`Plugin.tile_kinds` instead of the sizes: several kinds of tile (2.7);
- :meth:`Plugin.schedule` / :meth:`Plugin.refresh` — new data at given times
  (in the service): a changed picture puts the overlays on the photo again;
- :meth:`Plugin.service_thread` — work in the background of the ePiframe service;
- :meth:`Plugin.sensors` — sensors of the frame in Home Assistant (2.7).

:meth:`Plugin.oauth_login` — a login to a service with OAuth 2 on the plugin
page of the WebUI (:mod:`epiframe.plugins.oauth`).

Helpers (not hooks): :meth:`Plugin.report_problem` / :meth:`Plugin.report_success`
— the plugin's problems in the diagnostics, Home Assistant and the Telegram
notifications.
"""

import logging
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Protocol

from epiframe.config.base import ConfigBase, LegacyEntry
from epiframe.config.property import ConfigError, ConfigProperty, PropertyType
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Photo
from epiframe.plugins.problems import NOTIFY_AFTER, ProblemStore
from epiframe.plugins.schedule import Schedule
from epiframe.plugins.sensors import Sensor
from epiframe.processing.imagemagick import ImageMagick
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Tile, TileKind, TileSize
from epiframe.web.extensions import Action, Route, Website

if TYPE_CHECKING:
    from epiframe.plugins.oauth import OAuthLogin
    from epiframe.service.frame import Frame

CONFIG_FILE = "config.cfg"
DEFAULT_CONFIG_FILE = "default/config.default"
ENABLED = "is_enabled"
PLUGIN_PREFIX = "plugin:"  # of the source names of the plugins
HOOKS = (
    "source_photos",
    "source_changes",
    "fetch_photo",
    "preprocess_photo",
    "postprocess_photo",
    "tile_sizes",
    "tile_kinds",
    "draw_tile",
    "extend_api",
    "add_website",
    "add_action",
    "schedule",
    "refresh",
    "service_thread",
    "oauth_login",
    "sensors",
)


@dataclass(frozen=True)
class SourceChanges:
    """One answer of :meth:`Plugin.source_changes`.

    ``photos``: new or changed photos (a page of the whole listing when asked
    without a token); ``removed``: ids of the removed ones (not used in a whole
    listing); ``token``: where the next call goes on: the next page when
    ``more`` is set, else the changes after this answer (stored by ePiframe).
    """

    photos: Sequence[Photo] = ()
    removed: Sequence[str] = ()
    token: str = ""
    more: bool = False


class ListAgain(Exception):
    """Raised by :meth:`Plugin.source_changes` when it can't go on from the
    token (e.g. it expired): ePiframe lists the whole source again."""


class Settings(Protocol):
    """Read access to the ePiframe configuration."""

    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


@dataclass(frozen=True)
class PluginContext:
    """What ePiframe gives every plugin."""

    path: Path  # the plugin folder (absolute)
    logger: logging.Logger  # "epiframe.plugins.<folder>"
    global_config: Settings  # ePiframe's config.cfg


@dataclass(frozen=True)
class PhotoFile:
    """The photo file a processing hook edits in place."""

    path: Path
    photo: Photo | None  # None for the test-convert / convert commands
    width: int  # display size (image_width / image_height)
    height: int
    horizontal: bool  # False: vertical frame, the file is stored turned
    rotation: int  # of a vertical frame: 90 or 270
    image_magick: ImageMagick
    # the edges hidden by the frame's mount, as the viewer sees them (safe_margin_*
    # settings, all 0 by default), and those outside the photo area (photo_area):
    # keep text and stamps inside margins.bounds() of the upright photo
    margins: SafeMargins = field(default_factory=SafeMargins)
    # 2.7: the photo info (when taken, where, its caption; None: none), whole for
    # a plugin with photo_info, else only what the photo info stamp shows
    info: PhotoInfo | None = None
    # 2.7: the size (width, height) of the upright photo in the converted picture:
    # the display without the strips of tiles, outside the photo area and the
    # safe margins kept by the photo (None: unknown); a preprocess_photo plugin
    # that makes a picture of this shape gets it scaled, not cut or padded
    area: tuple[int, int] | None = None
    # 2.7: the ePiframe settings of this conversion: those of the frame, in the
    # WebUI preview with the settings of the display previewed; read the display
    # settings (display_type, epaper_color, ...) from here, not from global_config
    # (None before 2.7)
    config: Settings | None = None


class PluginConfig(ConfigBase):
    """``config.cfg`` of a plugin, validated by :meth:`Plugin.settings`."""

    def __init__(
        self,
        folder: Path,
        settings: Sequence[ConfigProperty],
        legacy: Sequence[LegacyEntry] = (),
    ):
        names = {setting.name for setting in settings}
        if ENABLED not in names:
            raise ConfigError(f"The plugin settings must contain {ENABLED!r}!")
        self._declared = list(settings)
        self._legacy = tuple(legacy)
        super().__init__(folder / CONFIG_FILE, folder / DEFAULT_CONFIG_FILE)

    def load_settings(self) -> list[ConfigProperty]:
        return self._declared

    def legacy_entries(self) -> Sequence[LegacyEntry]:
        return self._legacy


class Plugin:
    """Base class of plugins: override the metadata and the hooks you need."""

    name: ClassVar[str] = ""
    author: ClassVar[str] = ""
    description: ClassVar[str] = ""
    site: ClassVar[str] = ""
    info: ClassVar[str] = ""
    # the oldest ePiframe the plugin works with, "MAJOR.MINOR" (e.g. "2.4" for the
    # tiles); an older ePiframe doesn't load the plugin and says why
    requires: ClassVar[str] = ""
    # False: fetch_photo makes a new picture every time (a star map, a webcam):
    # ePiframe neither fetches it ahead nor keeps it for the offline pool
    cache_photos: ClassVar[bool] = True
    # 2.7: True: the processing hooks get the whole photo info in PhotoFile.info
    # (the place and the caption even when the photo info stamp doesn't show them)
    photo_info: ClassVar[bool] = False
    # renamed configuration entries (keep old config.cfg files working)
    LEGACY: ClassVar[Sequence[LegacyEntry]] = ()

    def __init__(self, context: PluginContext):
        if not self.name:
            raise ConfigError(f"The plugin in {context.path} has no name!")
        self.context = context
        self.path = context.path
        self.logger = context.logger
        self.global_config = context.global_config
        self.config = PluginConfig(context.path, self.settings(), self.LEGACY)

    # ------------------------------------------------------------- configuration

    def settings(self) -> list[ConfigProperty]:
        """Validated entries of ``config.cfg``; must contain ``is_enabled``.

        Entries of the default file that are not listed are plain strings.
        """
        # the service starts the service threads (of the enabled plugins) at its start
        restart = self.implements("service_thread")
        return [ConfigProperty(ENABLED, PropertyType.BOOLEAN, reset_needed=restart)]

    @property
    def enabled(self) -> bool:
        return bool(self.config.getint(ENABLED))

    @property
    def folder(self) -> str:
        return self.path.name

    @property
    def source(self) -> str:
        """The source name of this plugin's photos (``Photo.source``)."""
        return f"{PLUGIN_PREFIX}{self.folder}"

    def implements(self, hook: str) -> bool:
        """Whether the plugin overrides ``hook`` (ePiframe calls only those)."""
        if hook not in HOOKS:
            raise ValueError(f"Unknown plugin hook {hook!r}")
        return getattr(type(self), hook) is not getattr(Plugin, hook)

    def is_source(self) -> bool:
        """Whether the plugin is a photo source (``source_photos`` or
        ``source_changes``), enabled or not."""
        return self.implements("source_photos") or self.implements("source_changes")

    # -------------------------------------------------------------- photo source

    def source_photos(self) -> Iterable[Photo]:
        """All photos of the source: ``Photo(id, self.source, created)``.

        Called on every refresh; the photo index stores only the changes. The id
        identifies the photo within the source (e.g. a path or a remote id). An
        exception or an empty list while the index has photos of the source
        keeps them (the source is unavailable, e.g. a server that can't be
        reached); the problem is shown in the diagnostics.
        """
        return ()

    def source_changes(self, token: str | None) -> SourceChanges:
        """The changes of the source since ``token``, for a big library that
        can't be listed at every photo change (instead of :meth:`source_photos`).

        ``token=None``: the whole listing, a page at a time (``more``), run by
        the background indexing (nice 19, resumable: a stopped listing goes on
        with the token of its last page) when there is no token yet, the
        plugin's configuration changed, :class:`ListAgain` was raised or a week
        has passed. With a token: the changes since it, at every photo change
        (keep it quick). An exception keeps the photos of the source in the
        index (an unreachable server is not "all photos removed"); so does an
        empty whole listing while the index has photos of the source.
        """
        raise NotImplementedError

    def fetch_photo(self, photo: Photo, directory: Path, name: str) -> Path:
        """Put the file of ``photo`` into ``directory`` as ``name`` + extension.

        Return the path of the file. Without this hook ePiframe copies the
        local file ``photo.id`` (sources listing local files need nothing more).
        """
        raise NotImplementedError

    # ---------------------------------------------------------------- processing

    def preprocess_photo(self, photo: PhotoFile) -> None:
        """Edit the original photo (before the conversion for the display)."""

    def postprocess_photo(self, photo: PhotoFile) -> None:
        """Edit the converted photo (just before it is shown): an overlay.

        It is drawn on a copy of the clean converted photo, at every photo change
        and again when a plugin's :meth:`refresh` says its picture changed.
        """

    # ------------------------------------------------------------------- tiles

    def tile_sizes(self) -> Sequence[TileSize]:
        """The sizes of tile the plugin draws (``TileSize.SMALL``, ``WIDE``,
        ``LARGE``, ``STRIP``, ``CELLS``); the user picks one and its place in the
        grid. ``CELLS`` (2.6, ``requires = "2.6"``) is any rectangle of cells the
        user chooses: lay the content out by ``tile.cells``."""
        return ()

    def tile_kinds(self) -> Sequence[TileKind]:
        """The kinds of tile the plugin draws, instead of :meth:`tile_sizes`
        (2.7, ``requires = "2.7"``): e.g. the weather now, the next days and a
        meteogram, all from the data :meth:`refresh` got once. Each kind is a
        tile source of its own on the *Tiles* page; :meth:`draw_tile` gets its
        key in ``tile.kind``. A kind with ``options`` can be placed more than
        once, each tile with its values in ``tile.settings``, e.g.
        ``TileKind("text", "Text", [TileSize.WIDE, TileSize.CELLS],
        [TileOption("template", "Template", "{weekday}", lines=True)])``."""
        return ()

    def draw_tile(self, tile: Tile) -> None:
        """Draw the tile on ``tile.image`` (its part of the upright photo, RGB):
        what fits ``tile.size`` (and ``tile.edge`` of a strip; ``tile.cells``:
        its columns and rows of the grid, since 2.6; ``tile.kind`` and
        ``tile.settings``: see :meth:`tile_kinds`). It runs at every
        photo change and when the overlays are put on again (see
        :meth:`refresh`), after :meth:`postprocess_photo`.

        Draw with ``epiframe.tiles.paint.Painter(tile)``: the look the user
        chose (``tile.theme``, in the display's colors), the bundled fonts and
        texts that stay readable; names of days and months in ``tile.language``
        come from ``epiframe.tiles.names``. Set ``requires = "2.4"``."""

    # ---------------------------------------------------------------- schedule

    def schedule(self) -> Schedule | None:
        """When the service calls :meth:`refresh`, e.g.
        ``Schedule(every=timedelta(hours=1))`` or ``Schedule(at=("0:00",
        "sunset"))``: once at the start of the service, then at these times.
        ``None``: never (e.g. turned off in the plugin's settings)."""
        return None

    def refresh(self, frame: "Frame") -> bool:
        """Get new data at the times of :meth:`schedule`; return whether the
        picture of the plugin changed.

        It runs in a thread of the service; the drawing (:meth:`postprocess_photo`)
        runs in the photo update process: keep the data in a file in the plugin's
        folder. The changed pictures of all plugins are put on the photo together,
        within the working hours, not more often than every
        ``overlay_interval`` minutes (0: only with the next photo); the photo
        itself and the time of the next photo change stay. An exception is
        logged and reported as a problem of the plugin (:meth:`report_problem`)
        until a refresh works again.
        """
        return False

    # ------------------------------------------------------------------- login

    def oauth_login(self) -> "OAuthLogin | None":
        """The OAuth 2 login of the plugin (e.g. to Spotify):
        ``OAuthLogin(Provider(...), self.path)``, its app's settings from
        :attr:`config`; ``None``: not now (e.g. no client ID yet). The plugin
        page of the WebUI gets a *Login* tab; get the token with
        ``login.access_token()`` (``LoginNeeded``: report it as a problem)."""
        return None

    # ---------------------------------------------------------------- problems

    def report_problem(
        self, problem: str, *, notify_after: timedelta = NOTIFY_AFTER
    ) -> None:
        """The plugin has ``problem`` (e.g. "No connection to the API", "The login
        has expired: log in again on the plugin page"); it goes on until
        :meth:`report_success`.

        It is shown at once in the diagnostics, ``epiframe doctor`` and the
        problem entity of Home Assistant; a Telegram message comes when it has
        lasted ``notify_after`` (an hour: a short outage sends nothing;
        ``timedelta()``: at once, for what doesn't end by itself). Usable in
        every hook, in the service and in the photo update.
        """
        ProblemStore().report(self, problem, notify_after=notify_after)

    def report_success(self) -> None:
        """The plugin works (e.g. its data was read): a problem ends, and the
        time of this success is shown with the next one."""
        ProblemStore().succeeded(self)

    # ------------------------------------------------------------------ WebUI

    def extend_api(self, frame: "Frame") -> list[Route]:
        """REST API endpoints: ``Route("/api/...", view)``.

        The views must be declared with ``epiframe.web.api.api`` (login,
        validation of the parameters and the OpenAPI document come from it);
        routes outside ``/api/`` or undeclared views are skipped.
        """
        return []

    def add_action(self, frame: "Frame") -> list[Action]:
        """WebUI tool buttons, also run by ``/api/action=<id>``."""
        return []

    def add_website(self, frame: "Frame") -> list[Website]:
        """WebUI pages: ``Website(blueprint, menu=[MenuEntry(...)])``.

        The blueprint's routes are full paths (e.g. ``"/episync"``); the WebUI
        asks for the login on them, as on its own pages. 1.x form
        ``add_website(web_manager, users, backend)``: return the blueprints from
        this hook instead and the menu entries in ``Website.menu``.
        """
        return []

    # ---------------------------------------------------------------- service

    def service_thread(self, frame: "Frame", stop: threading.Event) -> None:
        """Body of a thread of the ePiframe service (runs once, in the
        background).

        Return when ``stop`` is set (the service stops), e.g. loop with
        ``while not stop.wait(60): ...``; the service doesn't wait long for it.
        An exception is logged and ends the thread. A picture instead of the
        photo for a time (e.g. the cover of the song playing):
        ``frame.show_temporary(Content(Kind.IMAGE, until, image=path,
        owner=self.folder))``, its end moved with ``frame.extend_temporary``.
        """

    # ---------------------------------------------------------- Home Assistant

    def sensors(self) -> Sequence[Sensor]:
        """Sensors of the frame's device in Home Assistant (over the MQTT of
        ``use_mqtt``), e.g. ``Sensor("pm2_5", "Outdoor PM2.5", read_pm,
        unit="µg/m³", device_class="pm25", state_class="measurement")``.

        Called once, when the plugin is enabled and Home Assistant is on; the
        values are read about every minute in the service (an exception is
        logged and the value is unknown). Disabling the plugin removes them.
        """
        return ()
