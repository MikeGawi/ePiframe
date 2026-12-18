"""The problems of the plugins, kept for every process.

A plugin reports a problem (:meth:`~epiframe.plugins.base.Plugin.report_problem`,
e.g. "no connection", "the login has expired") and its end
(:meth:`~epiframe.plugins.base.Plugin.report_success`); ePiframe reports an
exception of ``refresh()`` and of ``draw_tile()`` itself, and ends such a
problem when the hook works again. Plugins run in the service, in the update
process and are checked by ``epiframe doctor``, so the state is a small file
(``paths.PLUGIN_PROBLEMS_FILE``), by plugin folder, written under a lock.

A problem is shown at once in the diagnostics, ``epiframe doctor`` and the
problem entity of Home Assistant, with the last success; a Telegram message
comes once it has lasted ``notify_after`` (an hour by default: a short outage of
the internet sends nothing).
"""

import fcntl
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger

NOTIFY_AFTER = timedelta(hours=1)
LOCK_SUFFIX = ".lock"

log = get_logger("plugins")


class Reporter(Protocol):
    """What reports for a plugin (:class:`~epiframe.plugins.base.Plugin`)."""

    @property
    def folder(self) -> str: ...

    @property
    def name(self) -> str: ...


def _now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class PluginState:
    """The problem of the plugin ``name`` (empty: none) since ``since``, its
    Telegram message after ``notify_after``; ``by_core``: an exception reported
    by ePiframe; ``success``: the last success the plugin reported."""

    name: str
    problem: str = ""
    since: datetime | None = None
    notify_after: timedelta = NOTIFY_AFTER
    by_core: bool = False
    success: datetime | None = None

    def due(self, now: datetime) -> bool:
        """Whether the Telegram message is due."""
        if not self.problem or self.since is None:
            return False
        return now - self.since >= self.notify_after

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["since"] = self.since.timestamp() if self.since else None
        data["success"] = self.success.timestamp() if self.success else None
        data["notify_after"] = self.notify_after.total_seconds()
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "PluginState":
        return cls(
            str(data["name"]),
            str(data.get("problem") or ""),
            _time(data.get("since")),
            timedelta(seconds=float(data.get("notify_after", 3600))),
            bool(data.get("by_core")),
            _time(data.get("success")),
        )


def _time(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, int | float):
        raise TypeError(f"Not a time: {value}")
    return datetime.fromtimestamp(value).astimezone()


class ProblemStore:
    """The states of the plugins in the file ``path``."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path or paths.PLUGIN_PROBLEMS_FILE)

    def read(self) -> dict[str, PluginState]:
        """The states by plugin folder (none for a missing or damaged file)."""
        try:
            data = json.loads(self.path.read_text())
            return {
                str(folder): PluginState.from_json(state)
                for folder, state in data.items()
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def problems(self) -> dict[str, PluginState]:
        """The plugins with a problem now."""
        return {key: state for key, state in self.read().items() if state.problem}

    def report(
        self,
        plugin: Reporter,
        problem: str,
        *,
        notify_after: timedelta = NOTIFY_AFTER,
        by_core: bool = False,
    ) -> None:
        """``plugin`` has ``problem`` (its start stays while it goes on)."""

        def change(states: dict[str, PluginState]) -> None:
            state = states.get(plugin.folder, PluginState(plugin.name))
            since = state.since if state.problem else _now()
            states[plugin.folder] = replace(
                state,
                name=plugin.name,
                problem=problem,
                since=since,
                notify_after=notify_after,
                by_core=by_core,
            )

        self._update(change)

    def succeeded(self, plugin: Reporter, *, by_core: bool = False) -> None:
        """``plugin`` works: its problem ends (ePiframe ends only the problems it
        reported) and the plugin's own success is kept."""
        state = self.read().get(plugin.folder)
        if by_core and not (state and state.by_core):
            return  # nothing to change: no writing at every photo

        def change(states: dict[str, PluginState]) -> None:
            state = states.get(plugin.folder, PluginState(plugin.name))
            if by_core:
                state = replace(state, problem="", since=None, by_core=False)
            else:
                state = PluginState(plugin.name, success=_now())
            states[plugin.folder] = state

        self._update(change)

    def keep(self, folders: set[str]) -> None:
        """Forget the plugins that aren't loaded (removed or turned off)."""
        if set(self.read()) <= folders:
            return

        def change(states: dict[str, PluginState]) -> None:
            for folder in set(states) - folders:
                del states[folder]

        self._update(change)

    def _update(self, change: Callable[[dict[str, PluginState]], None]) -> None:
        """Change the states under the lock (a failure to write, e.g. a read-only
        data folder, is only logged)."""
        try:
            with _locked(self.path.with_name(self.path.name + LOCK_SUFFIX)):
                states = self.read()
                change(states)
                data = {key: state.to_json() for key, state in states.items()}
                write_text_atomic(self.path, json.dumps(data, indent=1) + "\n")
        except OSError as error:
            log.warning(f"Can't save the problems of the plugins: {error}")


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    with path.open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)
