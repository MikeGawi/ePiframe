"""The busy status icon of a photo change started by hand (``epiframe``,
``epiframe redisplay``); the service shows its own."""

from collections.abc import Iterator
from contextlib import contextmanager

from epiframe.config.property import ValueSource
from epiframe.core.logs import get_logger
from epiframe.display.icons import Icon, enabled_icons
from epiframe.display.process import DisplayProcess, PhotoDisplay

log = get_logger("update")


@contextmanager
def busy_icon(
    config: ValueSource, display: PhotoDisplay | None = None
) -> Iterator[None]:
    """Show the busy icon (if it is enabled) while the block changes the photo.

    The new photo ends it; after a failure (or Ctrl+C) it is taken off. The icon
    is drawn by a short-lived process, as in the service: this process doesn't
    hold the GPIO lines of the display while it gets the photo.
    """
    if Icon.BUSY not in enabled_icons(config):
        yield
        return
    display = display or DisplayProcess(lambda: config)
    _change(display, on=True)
    try:
        yield
    except BaseException:
        _change(display, on=False)
        raise


def _change(display: PhotoDisplay, *, on: bool) -> None:
    busy = (Icon.BUSY,)
    try:
        display.change_icons(on=busy if on else (), off=() if on else busy)
    except Exception as error:  # the icon must not stop the photo change
        log.error(f"Error showing the busy icon: {error}")
