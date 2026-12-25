"""Finds, orders and loads the plugins in the plugins folder.

Every subfolder with ``_plugin.py`` is a plugin, imported as
``<package>.<folder>._plugin``, so a plugin can import its own modules the same
way. The package (``plugins``) is bound to the plugins folder explicitly, so the
folder can live anywhere (``EPIFRAME_PLUGINS_DIR``). The
execution order is kept in ``order.cfg`` (``<package>.<folder>`` per line, as
1.x): listed plugins first, new ones after them by name. A plugin that can't be
loaded (an error, or it ``requires`` a newer ePiframe) is logged and skipped — it
doesn't stop ePiframe; :attr:`PluginManager.not_loaded` says why for the WebUI.
Plugins are loaded once: :meth:`PluginManager.waiting` names the folders changed
since then (loaded after a restart of the service).
"""

import importlib
import importlib.machinery
import importlib.util
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.photos.model import Photo
from epiframe.plugins.base import Plugin, PluginContext, Settings
from epiframe.plugins.network import without_secrets
from epiframe.version import UNKNOWN_VERSION, __version__, display_version

PLUGIN_FILE = "_plugin.py"
PLUGIN_MODULE = "_plugin"
ORDER_FILE = "order.cfg"
PACKAGE = "plugins"

log = get_logger("plugins")


def _release(version: str) -> tuple[int, ...]:
    """``(2, 4)`` of ``2.4``, ``(2, 4, 0)`` of ``2.4.0a1``; empty: no version."""
    match = re.match(r"\d+(\.\d+)*", version.strip())
    return tuple(int(part) for part in match[0].split(".")) if match else ()


def needs_newer(requires: str, version: str) -> str:
    """Why a plugin that ``requires`` an ePiframe version can't run on ePiframe
    ``version``; empty: it can. A development build (``0.0.0``) runs every
    plugin."""
    if not requires or version == UNKNOWN_VERSION:
        return ""
    needed = _release(requires)
    if not needed:
        return f"requires = {requires!r} is not a version like '2.4'"
    newer = _release(version)[: len(needed)] < needed
    return _older(requires, version) if newer else ""


def _older(requires: str, version: str) -> str:
    return (
        f"it needs ePiframe {requires} or newer, this is {display_version(version)}:"
        " update ePiframe"
    )


def identifier(folder: str) -> str:
    """A plugin name like ``folder``: without a suffix (``.github``), other
    characters than letters, digits and ``_`` replaced."""
    return re.sub(r"\W", "_", folder.split(".", maxsplit=1)[0])


class PluginManager:
    """The plugins of ``directory`` (imported as the package ``package``)."""

    def __init__(
        self,
        directory: Path | str,
        global_config: Settings,
        package: str = PACKAGE,
    ):
        self.directory = Path(directory).resolve()
        self.package = package
        self._global_config = global_config
        # folder -> why it wasn't loaded
        self.not_loaded: dict[str, str] = {}
        self._changed: set[str] = set()  # installed, updated or removed since
        if "." not in package:
            self._bind_package()
        self._loaded = set(self._folders())
        self.plugins = self._load()

    def _bind_package(self) -> None:
        # A regular package of the same name elsewhere on sys.path (e.g. the
        # plugins/ folder of a source checkout) would win over this folder.
        location = [str(self.directory)]
        module = sys.modules.get(self.package)
        if module is not None and list(getattr(module, "__path__", [])) == location:
            return
        spec = importlib.machinery.ModuleSpec(self.package, None, is_package=True)
        spec.submodule_search_locations = location
        sys.modules[self.package] = importlib.util.module_from_spec(spec)

    @property
    def order_file(self) -> Path:
        return self.directory / ORDER_FILE

    def read_order(self) -> list[str]:
        """``<package>.<folder>`` entries of ``order.cfg`` (empty without it)."""
        try:
            lines = self.order_file.read_text().splitlines()
        except OSError:
            return []
        return [line.strip() for line in lines if line.strip()]

    def save_order(self, order: Iterable[str]) -> None:
        write_text_atomic(self.order_file, "".join(f"{entry}\n" for entry in order))

    def _entry(self, folder: str) -> str:
        return f"{self.package}.{folder}"

    def _folders(self) -> list[str]:
        if not self.directory.is_dir():
            return []
        return sorted(
            item.name
            for item in self.directory.iterdir()
            if (item / PLUGIN_FILE).is_file()
        )

    def _ordered(self, folders: list[str]) -> list[str]:
        # listed ones in the order of the file, then the others (folders are sorted
        # by name and the sort is stable)
        order = self.read_order()
        rank = {entry: index for index, entry in enumerate(order)}
        return sorted(folders, key=lambda f: rank.get(self._entry(f), len(order)))

    def _load(self) -> list[Plugin]:
        folders = self._ordered(sorted(self._loaded))
        order = [self._entry(folder) for folder in folders]
        if order != self.read_order():  # write only changes (SD card)
            self.save_order(order)
        plugins = []
        for folder in folders:
            plugin = self._load_plugin(folder)
            if plugin is not None:
                plugins.append(plugin)
        return plugins

    def _load_plugin(self, folder: str) -> Plugin | None:
        if not folder.isidentifier():
            self._skip(
                folder,
                "the name must be a valid Python identifier (letters, digits, _),"
                f" e.g. rename it to {identifier(folder)!r}",
            )
            return None
        try:
            plugin_class = self._plugin_class(folder)
            newer = needs_newer(plugin_class.requires, __version__)
            if newer:
                self._skip(folder, newer)
                return None
            return plugin_class(
                PluginContext(
                    self.directory / folder,
                    without_secrets(get_logger(f"plugins.{folder}")),
                    self._global_config,
                )
            )
        except Exception as error:
            self._skip(folder, repr(error))
            return None

    def _plugin_class(self, folder: str) -> type[Plugin]:
        module = importlib.import_module(f"{self._entry(folder)}.{PLUGIN_MODULE}")
        plugin_class = module.Plugin
        if not (isinstance(plugin_class, type) and issubclass(plugin_class, Plugin)):
            raise TypeError("Plugin must subclass epiframe.plugins.base.Plugin")
        return plugin_class

    def _skip(self, folder: str, reason: str) -> None:
        log.error(f"Plugin {folder!r} not loaded: {reason}")
        self.not_loaded[folder] = reason

    def enabled(self) -> list[Plugin]:
        return [plugin for plugin in self.plugins if plugin.enabled]

    def mark_changed(self, folder: str) -> None:
        """``folder`` was installed, updated or removed after the plugins were
        loaded."""
        self._changed.add(folder)

    def waiting(self) -> list[str]:
        """The plugin folders changed since the plugins were loaded: marked, new
        or gone (copied or deleted by hand); loaded after a restart."""
        return sorted(self._changed | (set(self._folders()) ^ self._loaded))

    def with_hook(self, hook: str) -> list[Plugin]:
        """Enabled plugins implementing ``hook``, in the execution order."""
        return [plugin for plugin in self.enabled() if plugin.implements(hook)]

    def sources(self) -> list[Plugin]:
        """Enabled plugins with a photo source (``source_photos`` or
        ``source_changes``), in the execution order."""
        return [
            plugin
            for plugin in self.enabled()
            if plugin.implements("source_photos") or plugin.implements("source_changes")
        ]

    def source_of(self, photo: Photo) -> Plugin | None:
        """The enabled plugin whose source the photo comes from."""
        return next((p for p in self.sources() if p.source == photo.source), None)
