from pathlib import Path

import pytest
from PIL import Image

from epiframe.config.manager import ConfigManager
from epiframe.core import certificate
from epiframe.display import welcome as welcome_module
from epiframe.display.welcome import (
    NO_FOLDER,
    NO_NETWORK,
    OPEN,
    WEB_OFF,
    Welcome,
    welcome_image,
)
from epiframe.processing.orientation import Orientation, SafeMargins

ADDRESS = "http://192.168.1.20/"
WELCOME = Welcome(ADDRESS, (OPEN, "Photos: /home/pi/ePiframe/photos"))
NO_MARGINS = SafeMargins(0, 0, 0, 0)


def welcome(config: ConfigManager, found: str | None = "192.168.1.20") -> Welcome:
    return Welcome.from_config(config, lambda: found)


def test_texts(config: ConfigManager) -> None:
    photos = f"Photos: {Path(config.get('local_path')).absolute()}"
    assert welcome(config) == Welcome("", (WEB_OFF, photos))
    config.set("use_web", "1")
    config.set("web_port", "80")
    assert welcome(config) == Welcome("http://192.168.1.20/", (OPEN, photos))
    assert welcome(config, None) == Welcome("", (NO_NETWORK, photos))
    config.set("web_host", "10.0.0.5")
    config.set("use_local", "0")
    config.set("web_port", "8080")
    assert welcome(config) == Welcome("http://10.0.0.5:8080/", (OPEN, NO_FOLDER))


def test_https_address(config: ConfigManager, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("socket.gethostname", lambda: "frame")
    config.set("use_web", "1")
    config.set("web_https", "1")
    found = welcome(config)
    fingerprint = certificate.fingerprint(certificate.self_signed().certificate)
    assert fingerprint is not None

    assert found.address == "https://192.168.1.20/"
    assert found.lines[1] == f"Certificate SHA-256 {certificate.short(fingerprint)}"
    config.set("web_https_port", "8443")
    config.set("web_certificate", "/etc/ssl/frame.pem")  # trusted: no fingerprint
    assert welcome(config).address == "https://192.168.1.20:8443/"
    assert len(welcome(config).lines) == 2


def code_of(image: Image.Image, modules: list[bytes]) -> bool:
    """Whether the code is somewhere in ``image``, all its modules right."""
    black = image.convert("L").point(lambda value: value < 128, "1")
    data = black.load()
    assert data is not None
    size = len(modules)
    for pixels in range(2, 20):
        for top in range(image.height - size * pixels + 1):
            for left in range(image.width - size * pixels + 1):
                if all(
                    bool(data[left + x * pixels + pixels // 2, top + y * pixels])
                    == bool(module)
                    for y, row in enumerate(modules)
                    for x, module in enumerate(row)
                ):
                    return True
    return False


@pytest.mark.parametrize(
    ("size", "orientation"),
    [
        ((250, 122), Orientation()),
        ((250, 122), Orientation(turned=True)),
        ((250, 200), Orientation(horizontal=False, rotation=270)),
    ],
)
def test_code_can_be_read(size: tuple[int, int], orientation: Orientation) -> None:
    image = welcome_image(WELCOME, size, orientation, NO_MARGINS)
    assert image.size == size
    colors = image.getcolors()
    assert colors is not None
    assert {color for _, color in colors} == {(0, 0, 0), (255, 255, 255)}
    assert code_of(orientation.upright(image), welcome_module._modules(ADDRESS))


@pytest.mark.parametrize(
    ("shown", "size"),
    [(WELCOME, (128, 80)), (Welcome("", (NO_NETWORK, NO_FOLDER)), (250, 122))],
)
def test_texts_only(
    monkeypatch: pytest.MonkeyPatch, shown: Welcome, size: tuple[int, int]
) -> None:
    def never(*_: object) -> None:
        raise AssertionError("no code")

    monkeypatch.setattr(welcome_module, "_code", never)
    image = welcome_image(shown, size, Orientation(), NO_MARGINS)
    assert image.getcolors() != [(size[0] * size[1], (255, 255, 255))]


def test_https_without_a_fingerprint(
    config: ConfigManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    config.set("use_web", "1")
    config.set("web_https", "1")
    monkeypatch.setattr(certificate, "fingerprint", lambda _path: None)

    assert welcome(config).lines == (OPEN, welcome(config).lines[-1])
