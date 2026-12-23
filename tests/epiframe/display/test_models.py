import pytest

from epiframe.config.manager import ConfigManager
from epiframe.display import models
from epiframe.display.base import Capability
from epiframe.display.models import LEFT_OUT, MODELS
from epiframe.display.options import ColorMode


def test_keys_are_unique() -> None:
    assert len({model.key for model in MODELS}) == len(MODELS)
    assert len({(model.maker, model.label) for model in MODELS}) == len(MODELS)
    assert not LEFT_OUT.keys() & {model.driver for model in MODELS}


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.key)
def test_every_display_can_be_chosen(
    config: ConfigManager, model: models.Model
) -> None:
    config.set("display_type", "HDMI")
    config.set("epaper_color", "4 grays")

    model.apply(config)

    assert config.get("display_type") == "SPI"
    assert config.get("display") == model.driver
    assert models.mismatches(config) == []
    assert models.current(config) == model
    assert models.find(model.key) is model


def test_the_same_display_keeps_its_grays(config: ConfigManager) -> None:
    config.set("epaper_color", "4 grays")
    same = models.current(config)
    assert same is not None
    same.apply(config)
    assert config.get("epaper_color") == "4 grays"


def test_another_display_gets_its_color(config: ConfigManager) -> None:
    for key in ("epd7in3e/800x480/7 colors", "epd7in5_V2/800x480/BW"):
        model = models.find(key)
        assert model is not None
        model.apply(config)
        assert config.get("epaper_color") == model.color


def test_find_unknown() -> None:
    assert models.find("epd3in7/480x280/BW") is None


def test_default_configuration(config: ConfigManager) -> None:
    model = models.current(config)
    assert model is not None
    assert model.tested
    assert model.label == '7.5" V2, black and white, 800x480 (epd7in5_V2)'
    assert Capability.GRAY4 in model.extra


def test_variants_of_a_driver(config: ConfigManager) -> None:
    config.set("epaper_type", "pimoroni")  # any letter case
    config.set("display", "what")
    config.set("image_width", "400")
    config.set("image_height", "300")
    for color in (ColorMode.BW, ColorMode.BWR, ColorMode.BWY):
        config.set("epaper_color", color)
        model = models.current(config)
        assert model is not None
        assert model.color is color


@pytest.mark.parametrize(
    ("key", "tested"),
    [
        ("epd7in5_V2/800x480/BW", True),
        ("epd7in3f/800x480/7 colors", True),
        ("epd7in3e/800x480/7 colors", False),
    ],
)
def test_tested_on_a_real_panel(key: str, *, tested: bool) -> None:
    model = models.find(key)
    assert model is not None
    assert model.tested is tested


def test_turned_size(config: ConfigManager) -> None:
    config.set("image_width", "480")
    config.set("image_height", "800")
    assert models.current(config) is not None  # the Waveshare drivers turn it
    inky = models.find("inky_e673/800x480/7 colors")
    assert inky is not None
    assert not inky.fits((480, 800))


def test_spectra_text() -> None:
    model = models.find("epd7in3e/800x480/7 colors")
    assert model is not None
    assert model.label == '7.3" (E), 6 colors, 800x480 (epd7in3e)'


def test_mismatch_of_several_sizes(config: ConfigManager) -> None:
    config.set("epaper_type", "Pimoroni")
    config.set("display", "inky_uc8159")
    config.set("epaper_color", "BW+Red")
    assert models.mismatches(config) == [
        "image_width and image_height are 800x480, not 640x400 or 600x448",
        "epaper_color is BW+Red, not 7 colors or Other or BW",
    ]
    assert models.current(config) is None


def test_nothing_to_compare(config: ConfigManager) -> None:
    config.set("image_width", "")
    assert models.mismatches(config) == []
    assert models.current(config) is None
    config.set("display_type", "hdmi")
    assert models.of_driver(config) == []
