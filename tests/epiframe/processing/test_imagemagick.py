import json
import random
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageStat
from pytest_mock import MockerFixture

from epiframe.processing import imagemagick
from epiframe.processing.imagemagick import (
    CONVERT_OPTIONS,
    GRAY4_DITHERING,
    ROTATIONS,
    ConvertSettings,
    ImageMagick,
    ImageMagickError,
    Thumbnails,
    background_for,
    convert_arguments,
    decoding_arguments,
    pair_arguments,
)
from epiframe.processing.orientation import SafeMargins

ASSETS = Path(__file__).with_name("assets")
# convert commands of the 1.x ConvertManager for a matrix of settings
CASES_1X: list[dict[str, Any]] = [
    case
    for case in json.loads((ASSETS / "convert_1x.json").read_text())
    # new in 2.3: the photo is cut before it is scaled, the smooth background
    if case["config"]["background_color"].strip().lower() not in ("crop", "photo")
]
CONVERT = shutil.which("convert")
needs_imagemagick = pytest.mark.skipif(CONVERT is None, reason="needs ImageMagick")


class Config:
    def __init__(self, values: dict[str, str]) -> None:
        new = ("safe_margin_image", "auto_orientation", "epaper_enhance")
        defaults = dict.fromkeys(new, "0") | {
            "background_blur": "medium",
            "pair_gap": "auto",
        }
        self.values = defaults | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def test_options() -> None:
    assert CONVERT_OPTIONS == ("1", "2", "3", "4", "5", "6")
    assert ROTATIONS == (90, 270)


def dithered_once(arguments: list[str]) -> list[str]:
    """The 1.x arguments with the change of 2.3: ``-type`` doesn't dither again."""
    if "-type" in arguments:
        arguments.insert(arguments.index("-type"), "+dither")
    return arguments


@pytest.mark.parametrize(
    "case", CASES_1X, ids=[str(number) for number in range(len(CASES_1X))]
)
def test_arguments_match_1x(case: dict[str, Any]) -> None:
    config = Config(case["config"])
    thumbnails = Thumbnails.from_config(config) if case["thumbs"] else None

    arguments = convert_arguments(
        "source[0]",
        "target.bmp",
        ConvertSettings.from_config(config, case["hdmi"]),
        tuple(case["size"]),
        thumbnails,
    )

    binary, *expected = case["arguments"]
    assert binary == "bin"
    assert arguments == dithered_once(expected)


@pytest.mark.parametrize(
    ("size", "rotation", "expected"),
    [
        ((4608, 3072), 0, "crop"),  # 3:2 on 5:3: 10 % is cut off
        ((7360, 4912), 0, "crop"),  # nearly 3:2
        ((1920, 1080), 0, "crop"),
        ((4608, 3456), 0, "photo"),  # 4:3: 20 %
        ((3072, 4608), 0, "photo"),
        ((3072, 4608), 90, "crop"),  # a vertical photo on a vertical frame
        ((4608, 3072), 270, "photo"),
        ((4608, 3072), 180, "crop"),
        ((3000, 1000), 0, "photo"),  # a panorama
    ],
)
def test_automatic_background(
    size: tuple[int, int], rotation: int, expected: str
) -> None:
    settings = ConvertSettings(800, 480, background="auto", rotation=rotation)

    assert background_for(settings, size) == expected
    arguments = convert_arguments("in", "out", settings, size)
    assert arguments == convert_arguments(
        "in", "out", replace(settings, background=expected), size
    )


@pytest.mark.parametrize(
    ("color", "hdmi", "expected"),
    [
        ("BW", False, True),
        ("4 grays", False, True),
        ("BWR", False, False),
        ("BW", True, False),
    ],
)
def test_enhance_only_black_and_white_epaper(
    color: str, hdmi: bool, expected: bool
) -> None:
    entries = {"epaper_color": color, "epaper_enhance": "1"}
    config = Config(CASES_1X[0]["config"] | entries)

    assert ConvertSettings.from_config(config, hdmi=hdmi).enhance is expected


def test_enhance_arguments() -> None:
    settings = ConvertSettings(800, 480, enhance=True, rotation=90, contrast=10)

    arguments = convert_arguments("in", "out", settings, (400, 300))

    start = arguments.index("-colorspace")
    assert arguments[start : start + 12] == [
        *("-colorspace", "Gray", "-rotate", "90", "-resize", "800x480"),
        *("-contrast-stretch", "1%x1%", "-brightness-contrast", "0,10"),
        *("-unsharp", "0x0.8+0.8+0.02"),
    ]


@pytest.mark.parametrize(
    ("value", "tiny"),
    [
        ("light", "48x29!"),
        (" Medium ", "24x14!"),
        ("strong", "14x8!"),
        ("what", "24x14!"),
    ],
)
def test_blur(value: str, tiny: str) -> None:
    entries = {"background_color": "photo", "background_blur": value}
    config = Config(CASES_1X[0]["config"] | entries)
    settings = ConvertSettings.from_config(config, hdmi=False)

    arguments = convert_arguments("in", "out", settings, (3000, 4000))

    assert arguments[arguments.index("-scale") + 1] == tiny


def test_crop_before_scaling() -> None:
    arguments = convert_arguments(
        "in", "out", ConvertSettings(800, 480, background="crop"), (3000, 3000)
    )

    start = arguments.index("-crop")
    assert arguments[start : start + 5] == [
        "-crop",
        "100.000%x60.000%+0+0",
        "+repage",
        "-resize",
        "800x480!",
    ]


def test_settings_from_config() -> None:
    config = Config(
        CASES_1X[0]["config"]
        | {
            "convert_option": "9",
            "background_color": " CROP ",
            "horizontal": "0",
            "rotation": "270",
            "colors_num": "16",
            "invert_colors": "1",
        }
    )

    assert ConvertSettings.from_config(config, hdmi=True) == ConvertSettings(
        width=800,
        height=480,
        option="1",
        background="crop",
        invert=True,
        rotation=270,
        contrast=10,
        colors=16,
        bilevel=False,
    )
    assert ConvertSettings.from_config(config, hdmi=False).bilevel


@pytest.mark.parametrize(("hdmi", "grays"), [(False, True), (True, False)])
def test_settings_for_four_grays(hdmi: bool, grays: bool) -> None:
    config = Config(CASES_1X[0]["config"] | {"epaper_color": "4 grays"})

    settings = ConvertSettings.from_config(config, hdmi=hdmi)

    assert settings.grays is grays
    assert not settings.bilevel


@pytest.mark.parametrize("option", CONVERT_OPTIONS)
@pytest.mark.parametrize("invert", [False, True])
def test_four_gray_arguments(option: str, invert: bool) -> None:
    settings = ConvertSettings(
        80, 48, option=option, invert=invert, bilevel=False, grays=True
    )

    arguments = convert_arguments("in", "out.bmp", settings, (120, 60))

    reduce = ["-colorspace", "Gray", *GRAY4_DITHERING[option]]
    reduce += ["-negate"] if invert else []
    start = arguments.index("-colorspace")
    assert arguments[start : start + len(reduce)] == reduce
    assert arguments[start + len(reduce) : start + len(reduce) + 2] == [
        "-background",
        "white",
    ]
    end = arguments.index("-write")
    assert arguments[end - 3 : end] == ["+dither", "-type", "Palette"]


def test_arguments_with_spaces_in_paths() -> None:
    arguments = convert_arguments(
        "my photos/a b.jpg[0]",
        "out dir/photo.bmp",
        ConvertSettings(800, 480),
        (100, 100),
        Thumbnails("thumbs dir/o.jpg", "thumbs dir/c.jpg"),
    )

    assert arguments[0] == "my photos/a b.jpg[0]"
    for path in ("out dir/photo.bmp", "thumbs dir/o.jpg", "thumbs dir/c.jpg"):
        assert path in arguments


# ------------------------------------------------------------------- runner


def completed(stdout: str = "", stderr: str = "", code: int = 0) -> Any:
    return subprocess.CompletedProcess([], code, stdout, stderr)


@pytest.fixture
def run(mocker: MockerFixture) -> Any:
    return mocker.patch.object(subprocess, "run", return_value=completed())


def test_run(run: Any) -> None:
    run.return_value = completed("out\n")

    assert ImageMagick("/usr/bin/convert", timeout=5).run(["a b.jpg", "x"]) == "out\n"
    run.assert_called_once_with(
        ["/usr/bin/convert", "a b.jpg", "x"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=5,
        check=False,
    )


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (
            completed(stderr="convert: no decode delegate\n", code=1),
            "convert: no decode delegate",
        ),
        (completed(code=2), "convert: exit code 2"),
    ],
)
def test_run_failure(run: Any, result: Any, message: str) -> None:
    run.return_value = result

    with pytest.raises(ImageMagickError, match=message):
        ImageMagick("/usr/bin/convert").run(["x"])


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("no such file: convert"),
        subprocess.TimeoutExpired("convert", 1),
    ],
)
def test_run_cannot_run(run: Any, error: Exception) -> None:
    run.side_effect = error

    with pytest.raises(ImageMagickError) as raised:
        ImageMagick("convert").run(["x"])
    assert raised.value.__cause__ is error


def test_warnings_are_not_errors(run: Any) -> None:
    run.return_value = completed("JPEG", "Corrupt JPEG data: 2 extraneous bytes")

    assert ImageMagick("convert").image_format("a.jpg") == "JPEG"


@pytest.mark.parametrize(
    ("method", "output", "expected", "arguments"),
    [
        (
            "size",
            "1200,960,TopLeft",
            (1200, 960),
            ["a.jpg[0]", "-format", "%w,%h,%[orientation]", "info:"],
        ),
        ("image_format", "JPEG\n", "JPEG", ["a.jpg[0]", "-format", "%m", "info:"]),
        (
            "orientation",
            "6",
            "6",
            ["a.jpg[0]", "-quiet", "-format", "%[EXIF:Orientation]", "info:"],
        ),
    ],
)
def test_info(
    run: Any, method: str, output: str, expected: object, arguments: list[str]
) -> None:
    run.return_value = completed(output)

    assert getattr(ImageMagick("convert"), method)("a.jpg") == expected
    assert run.call_args.args[0] == ["convert", "-ping", *arguments]


def test_ping(run: Any) -> None:
    run.return_value = completed("4000|3000\n")

    assert ImageMagick("convert").ping("a.heic", "%w|%h") == "4000|3000"
    assert run.call_args.args[0] == [
        "convert",
        "-ping",
        "a.heic[0]",
        "-quiet",
        "-format",
        "%w|%h",
        "info:",
    ]


@pytest.mark.parametrize("output", ["", "x", "1,2", "1,2,3,4", "a,b,TopLeft"])
def test_unknown_size(run: Any, output: str) -> None:
    run.return_value = completed(output)

    with pytest.raises(ImageMagickError, match=r"Unknown size of a\.jpg"):
        ImageMagick("convert").size("a.jpg")


@pytest.mark.parametrize(
    ("rotation", "sideways", "expected"),
    [
        (0, False, "800x480"),
        (0, True, "480x800"),
        (180, False, "800x480"),
        (90, False, "480x800"),
        (270, True, "800x480"),
    ],
)
def test_jpeg_size_in_the_stored_orientation(
    rotation: int, sideways: bool, expected: str
) -> None:
    settings = ConvertSettings(800, 480, rotation=rotation)

    assert decoding_arguments(settings, sideways) == [
        "-define",
        f"jpeg:size={expected}",
    ]


def test_jpeg_size_covers_the_thumbnail() -> None:
    arguments = decoding_arguments(ConvertSettings(212, 104))

    assert arguments == ["-define", "jpeg:size=212x200"]


@pytest.mark.parametrize(
    ("output", "full", "expected", "calls"),
    [
        ("JPEG,hotword 3", "", "hotword 3", 1),
        ("JPEG,", "", "", 1),
        ("GIF,a, b", "", "a, b", 1),
        ("PNG,", "hotword 3\n", "hotword 3", 2),
    ],
)
def test_comment(run: Any, output: str, full: str, expected: str, calls: int) -> None:
    run.side_effect = [completed(output), completed(full)]

    assert ImageMagick("convert").comment("a.jpg") == expected
    assert run.call_count == calls


@pytest.mark.parametrize(
    ("auto_orient", "orientation", "size", "sideways"),
    [
        (True, "RightTop", (960, 1200), True),
        (True, "BottomRight", (1200, 960), False),
        (False, "RightTop", (1200, 960), False),
    ],
)
def test_convert_turned_photo(
    run: Any,
    auto_orient: bool,
    orientation: str,
    size: tuple[int, int],
    sideways: bool,
) -> None:
    run.side_effect = [completed(f"1200,960,{orientation}"), completed()]
    settings = ConvertSettings(800, 480, background="photo", auto_orient=auto_orient)

    ImageMagick("convert").convert("a.jpg", "photo.bmp", settings)

    arguments = run.call_args.args[0][1:]
    assert arguments == [
        *decoding_arguments(settings, sideways),
        *convert_arguments("a.jpg[0]", "photo.bmp", settings, size),
    ]
    assert ("-auto-orient" in arguments) is auto_orient


@pytest.mark.parametrize(
    ("orientation", "turned"),
    [("", False), ("1", False), ("Undefined", False), ("6", True)],
)
def test_auto_orient(run: Any, orientation: str, turned: bool) -> None:
    run.return_value = completed(orientation)

    assert ImageMagick("convert").auto_orient("a.jpg") is turned

    commands = [call.args[0] for call in run.call_args_list]
    assert (["convert", "a.jpg", "-auto-orient", "a.jpg"] in commands) is turned


def test_convert(run: Any) -> None:
    run.side_effect = [completed("1200,960,Undefined"), completed()]
    settings = ConvertSettings(800, 480)

    ImageMagick("convert").convert("a.jpg", "photo.bmp", settings)

    assert run.call_args.args[0] == [
        "convert",
        *decoding_arguments(settings),
        *convert_arguments("a.jpg[0]", "photo.bmp", settings, (1200, 960)),
    ]


# ------------------------------------------------------- real ImageMagick


@needs_imagemagick
@pytest.mark.parametrize(
    ("settings", "mode"),
    [
        (ConvertSettings(80, 48), "1"),
        (ConvertSettings(80, 48, background="photo", rotation=90), "1"),
        (ConvertSettings(80, 48, bilevel=False, colors=8, background="crop"), "P"),
        (ConvertSettings(80, 48, bilevel=False, grays=True), "P"),
    ],
)
def test_real_conversion(tmp_path: Path, settings: ConvertSettings, mode: str) -> None:
    source = tmp_path / "my photo.jpg"
    Image.new("RGB", (120, 60), "red").save(source)
    magick = ImageMagick(str(CONVERT))
    thumbnails = Thumbnails(
        str(tmp_path / "o thumb.jpg"), str(tmp_path / "c thumb.jpg")
    )

    magick.convert(str(source), str(tmp_path / "out photo.bmp"), settings, thumbnails)

    with Image.open(tmp_path / "out photo.bmp") as image:
        assert image.size == (80, 48)
        assert image.mode == mode
    assert Path(thumbnails.original).exists()
    assert Path(thumbnails.converted).exists()
    assert magick.size(str(source)) == (120, 60)
    assert magick.image_format(str(source)) == "JPEG"


@needs_imagemagick
@pytest.mark.parametrize("option", CONVERT_OPTIONS)
def test_real_four_grays(tmp_path: Path, option: str) -> None:
    source = tmp_path / "gradient.png"
    Image.linear_gradient("L").resize((120, 60)).convert("RGB").save(source)
    settings = ConvertSettings(80, 48, option=option, bilevel=False, grays=True)

    ImageMagick(str(CONVERT)).convert(str(source), str(tmp_path / "out.bmp"), settings)

    with Image.open(tmp_path / "out.bmp") as image:
        levels = set(image.convert("L").tobytes())
    # the evenly spaced grays of the 4-gray buffer (white: the background)
    assert levels <= {0, 85, 170, 255}
    assert len(levels) >= 3


@needs_imagemagick
def test_real_errors(tmp_path: Path) -> None:
    broken = tmp_path / "broken.jpg"
    broken.write_text("not an image")
    magick = ImageMagick(str(CONVERT))

    with pytest.raises(ImageMagickError):
        magick.size(str(broken))
    with pytest.raises(ImageMagickError):
        ImageMagick(sys.executable + "-missing").size(str(broken))


@needs_imagemagick
def test_real_comment_and_orientation(tmp_path: Path) -> None:
    photo = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotated, shown 90 degrees clockwise
    Image.new("RGB", (40, 20), "blue").save(photo, exif=exif)
    magick = ImageMagick(str(CONVERT))
    magick.run([str(photo), "-set", "comment", "hotword 3", str(photo)])

    assert magick.comment(str(photo)) == "hotword 3"
    assert magick.orientation(str(photo)) == "6"
    assert magick.auto_orient(str(photo))
    assert magick.size(str(photo)) == (20, 40)
    assert not magick.auto_orient(str(photo))


@needs_imagemagick
def test_real_png_comment(tmp_path: Path) -> None:
    photo = str(tmp_path / "a.png")
    magick = ImageMagick(str(CONVERT))
    magick.run(["-size", "8x8", "xc:red", "-set", "comment", "hotword 3", photo])

    assert magick.comment(photo) == "hotword 3"


@needs_imagemagick
@pytest.mark.parametrize("background", ["crop", "photo"])
@pytest.mark.parametrize("rotation", [90, 270])
@pytest.mark.parametrize("size", [(600, 200), (200, 600)])
def test_real_background_of_a_vertical_frame(
    tmp_path: Path, size: tuple[int, int], rotation: int, background: str
) -> None:
    """A photo turned for a vertical frame = the same photo turned before."""
    photo = Image.linear_gradient("L").resize(size).convert("RGB")
    photo.paste((250, 250, 250), (40, 40, 140, 90))
    photo.save(tmp_path / "photo.png")
    # ImageMagick turns clockwise, Pillow counterclockwise
    photo.rotate(-rotation, expand=True).save(tmp_path / "turned.png")
    settings = ConvertSettings(160, 96, background=background, bilevel=False)
    converted = []
    for name, degrees in (("photo.png", rotation), ("turned.png", 0)):
        target = tmp_path / f"{name}.bmp"
        ImageMagick(str(CONVERT)).convert(
            str(tmp_path / name), str(target), replace(settings, rotation=degrees)
        )
        with Image.open(target) as image:
            assert image.size == (160, 96)
            converted.append(image.convert("L"))

    assert ImageStat.Stat(ImageChops.difference(*converted)).mean[0] < 2


@needs_imagemagick
@pytest.mark.parametrize("background", ["white", "crop", "photo"])
@pytest.mark.parametrize("auto_level", [False, True])
def test_real_enhancement(tmp_path: Path, background: str, auto_level: bool) -> None:
    """A pale photo gets the full range, also next to the empty (white) area."""
    source = tmp_path / "pale.png"
    pale = Image.linear_gradient("L").resize((300, 300))
    pale.point(lambda value: 100 + value // 4).convert("RGB").save(source)
    settings = ConvertSettings(
        *(160, 96), background=background, bilevel=False, grays=True, enhance=True
    )
    settings = replace(settings, auto_level=auto_level)

    ImageMagick(str(CONVERT)).convert(str(source), str(tmp_path / "a.bmp"), settings)

    with Image.open(tmp_path / "a.bmp") as image:
        photo = image.convert("L").crop((40, 0, 120, 96))
    top, bottom = photo.crop((0, 0, 80, 10)), photo.crop((0, 86, 80, 96))
    assert ImageStat.Stat(top).mean[0] < 40
    assert ImageStat.Stat(bottom).mean[0] > 215


@needs_imagemagick
def test_real_blurred_background_has_no_steps(tmp_path: Path) -> None:
    """Next to the photo the background changes slowly (1.x: visible squares)."""
    source = tmp_path / "photo.png"
    noise = random.Random(1).randbytes(200 * 600)  # noqa: S311
    Image.frombytes("L", (200, 600), noise).convert("RGB").save(source)
    settings = ConvertSettings(160, 96, background="photo", bilevel=False)

    ImageMagick(str(CONVERT)).convert(str(source), str(tmp_path / "a.bmp"), settings)

    with Image.open(tmp_path / "a.bmp") as image:
        side = image.convert("L").crop((0, 0, 60, 96))
    moved = ImageChops.offset(side, 1, 0).crop((1, 0, 60, 96))
    steps = ImageChops.difference(side.crop((1, 0, 60, 96)), moved)
    # 9-19 for such photos, more than 100 with squares
    assert steps.histogram()[30:] == [0] * 226


@needs_imagemagick
@pytest.mark.parametrize("background", ["white", "crop", "photo"])
@pytest.mark.parametrize("rotation", [0, 90])
def test_real_turned_photo(tmp_path: Path, background: str, rotation: int) -> None:
    """A photo with an EXIF orientation = the same photo stored upright."""
    upright = Image.linear_gradient("L").resize((1200, 1800)).convert("RGB")
    upright.paste((200, 0, 0), (0, 0, 600, 400))
    upright.save(tmp_path / "upright.png")
    exif = Image.Exif()
    exif[0x0112] = 8  # Orientation: shown 90 degrees counterclockwise
    stored = upright.transpose(Image.Transpose.ROTATE_270)
    stored.save(tmp_path / "turned.jpg", exif=exif, quality=95)
    settings = ConvertSettings(
        *(160, 96),
        background=background,
        rotation=rotation,
        auto_orient=True,
        bilevel=False,
    )
    converted = []
    for name in ("upright.png", "turned.jpg"):
        target = tmp_path / f"{name}.bmp"
        ImageMagick(str(CONVERT)).convert(str(tmp_path / name), str(target), settings)
        with Image.open(target) as image:
            converted.append(image.convert("L"))

    difference = ImageStat.Stat(ImageChops.difference(*converted)).mean[0]
    assert difference < 4  # of 255: the JPEG is scaled while decoding


@needs_imagemagick
@pytest.mark.parametrize("option", CONVERT_OPTIONS)
@pytest.mark.parametrize("grays", [False, True])
def test_real_colors_are_not_changed_by_the_single_dithering(
    tmp_path: Path, option: str, grays: bool
) -> None:
    source = tmp_path / "gradient.png"
    Image.linear_gradient("L").resize((160, 96)).convert("RGB").save(source)
    settings = ConvertSettings(160, 96, option=option, bilevel=not grays, grays=grays)
    once = convert_arguments(str(source), str(tmp_path / "1.bmp"), settings, (160, 96))
    twice = [value.replace("1.bmp", "2.bmp") for value in once]
    del twice[twice.index("-type") - 1]  # the last +dither
    magick = ImageMagick(str(CONVERT))

    magick.run(once)
    magick.run(twice)

    assert (tmp_path / "1.bmp").read_bytes() == (tmp_path / "2.bmp").read_bytes()


def test_timeout_default() -> None:
    assert ImageMagick("convert").timeout == imagemagick.TIMEOUT


@needs_imagemagick
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_photo_safe_margins(tmp_path: Path, rotation: int) -> None:
    source = tmp_path / "photo.png"
    target = tmp_path / "converted.bmp"
    Image.new("RGB", (100, 100), "black").save(source)
    margins = SafeMargins(7, 11, 13, 17).stored(rotation)
    settings = ConvertSettings(
        80, 60, background="crop", bilevel=False, rotation=rotation, margins=margins
    )
    ImageMagick(str(CONVERT)).convert(str(source), str(target), settings)
    with Image.open(target) as image:
        assert image.size == (80, 60)
        assert image.convert("L").point(
            lambda value: 255 - value
        ).getbbox() == margins.bounds(image.size)


def test_image_safe_margin_settings() -> None:
    config = Config(
        CASES_1X[0]["config"]
        | {
            "horizontal": "0",
            "rotation": "270",
            "safe_margin_image": "1",
            "safe_margin_left": "7",
            "safe_margin_top": "11",
            "safe_margin_right": "13",
            "safe_margin_bottom": "17",
        }
    )
    settings = ConvertSettings.from_config(config, hdmi=True)
    assert settings.margins == SafeMargins(11, 13, 17, 7)
    arguments = convert_arguments("in", "out.bmp", settings, (120, 60))
    canvas = arguments.index("NorthWest")
    assert arguments[canvas + 1 : canvas + 3] == ["-extent", "800x480-11-13"]
    assert arguments[canvas - 3 : canvas - 1] == ["-background", "white"]

    rest = replace(settings, rest="#ff0000")
    arguments = convert_arguments("in", "out.bmp", rest, (120, 60))
    canvas = arguments.index("NorthWest")
    assert arguments[canvas - 3 : canvas - 1] == ["-background", "#ff0000"]


@pytest.mark.parametrize(
    ("safe", "expected"),
    [("1", SafeMargins(7, 0, 200, 0)), ("0", SafeMargins(0, 0, 200, 0))],
)
def test_strips_of_tiles_take_their_edges(safe: str, expected: SafeMargins) -> None:
    config = Config(
        CASES_1X[0]["config"]
        | {
            "safe_margin_image": safe,
            "safe_margin_left": "7",
            "safe_margin_top": "0",
            "safe_margin_right": "9",
            "safe_margin_bottom": "0",
        }
    )

    settings = ConvertSettings.from_config(
        config, hdmi=True, reserved=SafeMargins(right=200)
    )

    # the wider of the safe margin and the strip on each edge
    assert settings.margins == expected


@pytest.mark.parametrize("margins", [SafeMargins(left=80), SafeMargins(top=60)])
def test_image_safe_margins_require_visible_area(margins: SafeMargins) -> None:
    settings = ConvertSettings(80, 60, margins=margins)
    with pytest.raises(ImageMagickError, match="no visible image area"):
        convert_arguments("in", "out.bmp", settings, (120, 60))


# ----------------------------------------------------------------- pairs


@pytest.mark.parametrize(
    ("stacked", "gap_size", "append"),
    [(False, "4x48", "+append"), (True, "40x4", "-append")],
)
def test_pair_arguments(stacked: bool, gap_size: str, append: str) -> None:
    half = ConvertSettings(40, 48, background="black", auto_orient=True)

    arguments = pair_arguments(
        [("a.jpg[0]", (60, 90)), ("b.jpg[0]", (40, 100))], "pair.jpg", half, stacked, 4
    )

    assert arguments[:2] == ["-define", "jpeg:size=48x48"]
    assert arguments.count("-auto-orient") == 2
    assert arguments.count("40x48") >= 2  # each photo fills its half
    assert ["-size", gap_size, "xc:black"] == arguments[
        arguments.index("-size") : arguments.index("-size") + 3
    ]
    assert arguments.index("a.jpg[0]") < arguments.index("-size")
    assert arguments.index("-size") < arguments.index("b.jpg[0]")
    assert arguments[-4:] == [append, "-quality", "92", "pair.jpg"]


@pytest.mark.parametrize(
    ("background", "value", "color"),
    [
        ("black", "auto", "black"),
        ("photo", "auto", "white"),
        ("white", " Black ", "black"),
        ("black", "white", "white"),
        ("white", "what", "white"),
    ],
)
def test_pair_gap_color(background: str, value: str, color: str) -> None:
    entries = {"background_color": background, "pair_gap": value}
    config = Config(CASES_1X[0]["config"] | entries)
    half = ConvertSettings.from_config(config, hdmi=False)

    arguments = pair_arguments(
        [("a.jpg", (60, 90)), ("b.jpg", (60, 90))], "pair.jpg", half, False, 4
    )

    assert f"xc:{color}" in arguments


def test_pair_arguments_without_gap() -> None:
    half = ConvertSettings(40, 48, pair_gap="none")

    arguments = pair_arguments(
        [("a.jpg", (60, 90)), ("b.jpg", (60, 90))], "pair.jpg", half, False, 0
    )

    assert "-size" not in arguments
    assert not [argument for argument in arguments if argument.startswith("xc:")]
    assert arguments[-4:] == ["+append", "-quality", "92", "pair.jpg"]


def test_pair(run: Any) -> None:
    run.side_effect = [
        completed("60,90,Undefined"),
        completed("100,40,RightTop"),  # turned upright: 40x100
        completed(),
    ]
    half = ConvertSettings(40, 48, auto_orient=True)

    ImageMagick("convert").pair(
        ("a.jpg", "b.jpg"), "pair.jpg", half, stacked=False, gap=2
    )

    assert run.call_args.args[0] == [
        "convert",
        *pair_arguments(
            [("a.jpg[0]", (60, 90)), ("b.jpg[0]", (40, 100))],
            "pair.jpg",
            half,
            False,
            2,
        ),
    ]


@needs_imagemagick
@pytest.mark.parametrize("background", ["white", "crop", "photo", "auto"])
def test_real_pair(tmp_path: Path, background: str) -> None:
    for name, size, color in (("a", (60, 90), "red"), ("b", (40, 100), "blue")):
        Image.new("RGB", size, color).save(tmp_path / f"{name}.jpg")
    half = ConvertSettings(39, 48, background=background)

    ImageMagick(str(CONVERT)).pair(
        (str(tmp_path / "a.jpg"), str(tmp_path / "b.jpg")),
        str(tmp_path / "pair.jpg"),
        half,
        stacked=False,
        gap=2,
    )

    with Image.open(tmp_path / "pair.jpg") as pair:
        assert pair.size == (80, 48)
        red, blue = pair.convert("RGB").getpixel((19, 24)), pair.getpixel((60, 24))
    assert red[0] > 200 > red[2]  # type: ignore[index]
    assert blue[2] > 200 > blue[0]  # type: ignore[index]
