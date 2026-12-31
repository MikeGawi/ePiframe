import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from epiframe.config import paths
from epiframe.photos.info import PhotoInfo
from epiframe.processing.imagemagick import ImageMagickError
from epiframe.processing.orientation import SafeMargins
from epiframe.temporary.model import Content, ContentFile, Kind, Layout
from epiframe.update import UpdateError
from epiframe.update.commands import FileCommands
from epiframe.update.pipeline import Pipeline
from tests.epiframe.photos.test_details import write_photo
from tests.epiframe.update.conftest import add_photo, make_plugin

MakeCommands = Callable[..., FileCommands]


@pytest.fixture
def make_commands(make_pipeline: Callable[..., Pipeline]) -> MakeCommands:
    def make(**entries: str) -> FileCommands:
        return FileCommands(make_pipeline(**entries))

    return make


def test_test_convert_of_a_file(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    file = add_photo(tmp_path / "photos", "a.jpg")

    make_commands().test_convert(file)

    # the file becomes the original photo (the WebUI and the bot offer it)
    assert Path("origphoto.jpg").read_bytes() == file.read_bytes()
    assert Path("photo.bmp").read_bytes() == file.read_bytes()
    assert magick.convert.call_args.args[3] is not None  # with thumbnails


def test_test_convert_of_the_original(
    make_commands: MakeCommands, tmp_path: Path
) -> None:
    original = add_photo(tmp_path, "origphoto.png")

    make_commands().test_convert()

    assert Path("photo.bmp").read_bytes() == original.read_bytes()


def test_test_convert_with_the_photo_info(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    file = tmp_path / "photos" / "a.jpg"
    file.parent.mkdir()
    write_photo(file, original="2021:03:04 05:06:07")
    magick.comment.return_value = "Grandma"
    commands = make_commands(show_photo_info="1", info_caption="1")

    commands.test_convert(file)

    info = PhotoInfo(datetime(2021, 3, 4, 5, 6, 7), caption="Grandma")
    assert commands.pipeline.stored_info() == info
    assert Path("photos.db").exists()  # the place names are kept there

    make_commands(show_photo_info="0").test_convert(file)  # off: the old info goes
    assert not commands.pipeline.info_file.exists()


def test_test_convert_with_the_info_for_a_plugin(
    make_commands: MakeCommands,
    magick: MagicMock,
    plugins: MagicMock,
    tmp_path: Path,
) -> None:
    file = tmp_path / "photos" / "a.jpg"
    file.parent.mkdir()
    write_photo(file, original="2021:03:04 05:06:07")
    magick.comment.return_value = "Grandma"
    caption = make_plugin(postprocess_photo=None)
    caption.photo_info = True
    plugins.with_hook.side_effect = lambda hook: [caption]

    make_commands(show_photo_info="0").test_convert(file)

    (photo,) = caption.postprocess_photo.call_args.args
    assert photo.info == PhotoInfo(datetime(2021, 3, 4, 5, 6, 7), caption="Grandma")


def test_test_convert_without_original(make_commands: MakeCommands) -> None:
    with pytest.raises(UpdateError, match=re.escape("No file: origphoto.*!")):
        make_commands().test_convert()


def test_test_convert_of_a_missing_file(make_commands: MakeCommands) -> None:
    with pytest.raises(UpdateError, match=re.escape("No file: gone.jpg!")):
        make_commands().test_convert(Path("gone.jpg"))


def test_test_display(
    make_commands: MakeCommands, display: MagicMock, tmp_path: Path
) -> None:
    converted = add_photo(tmp_path, "photo.bmp")
    file = add_photo(tmp_path, "ready.bmp")
    commands = make_commands()

    commands.test_display()
    commands.test_display(file)

    assert [call.args for call in display.show.call_args_list] == [
        (Path("photo.bmp"),),
        (file,),
    ]
    assert converted.exists()


def test_test_display_without_file(
    make_commands: MakeCommands, display: MagicMock
) -> None:
    with pytest.raises(UpdateError, match=re.escape("No file: photo.bmp!")):
        make_commands().test_display()

    display.show.assert_not_called()


def test_redisplay(
    make_commands: MakeCommands, display: MagicMock, tmp_path: Path
) -> None:
    uploaded = add_photo(tmp_path, "origphoto.jpg")

    make_commands().redisplay()

    assert Path("photo.bmp").read_bytes() == uploaded.read_bytes()
    display.show.assert_called_once_with(Path("photo.bmp"))


def test_convert(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    source = add_photo(tmp_path / "photos", "my.photo.jpg")
    content = source.read_bytes()

    target = make_commands(auto_orientation="1").convert(source, tmp_path / "a.b.jpg")

    assert target == tmp_path / "a.b.bmp"  # 1.x: "ab.bmp"
    assert target.read_bytes() == content
    assert not (tmp_path / "clean_a.b.bmp").exists()  # only the frame keeps one
    assert source.read_bytes() == content  # 1.x turned the source itself
    assert magick.convert.call_args.args[0] != str(source)  # a copy is converted
    assert magick.convert.call_args.args[3] is None  # no thumbnails


def test_convert_into_a_folder(make_commands: MakeCommands, tmp_path: Path) -> None:
    source = add_photo(tmp_path / "photos", "a.jpg")
    folder = tmp_path / "converted"
    folder.mkdir()

    assert make_commands().convert(source, folder) == folder / "a.bmp"
    assert (folder / "a.bmp").exists()


def test_convert_of_a_missing_file(make_commands: MakeCommands) -> None:
    with pytest.raises(UpdateError, match=re.escape("No file: gone.jpg!")):
        make_commands().convert(Path("gone.jpg"), Path("out.bmp"))


def test_convert_of_an_unknown_format(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("not a photo")
    magick.image_format.side_effect = ImageMagickError("convert: no decode delegate")

    with pytest.raises(
        UpdateError,
        match=re.escape(f"Unknown file {source} format! convert: no decode"),
    ):
        make_commands().convert(source, tmp_path / "out.bmp")


@pytest.mark.parametrize(("horizontal", "size"), [("1", (100, 60)), ("0", (100, 60))])
def test_calibrate(
    make_commands: MakeCommands, horizontal: str, size: tuple[int, int]
) -> None:
    make_commands(
        image_width="100",
        image_height="60",
        horizontal=horizontal,
        safe_margin_left="5",
        safe_margin_bottom="7",
    ).calibrate()

    # the stored size of the display, turned like the photos
    with Image.open("photo.bmp") as pattern:
        assert pattern.format == "BMP"
        assert pattern.size == size
    with Image.open("photo_thumb.jpg") as thumbnail:
        assert max(thumbnail.size) <= 200
    assert not Path(".photo.bmp").exists()


def test_calibrate_gets_no_overlays(make_commands: MakeCommands) -> None:
    commands = make_commands()
    commands.pipeline.clean.write_bytes(b"clean")

    commands.calibrate()

    assert not commands.pipeline.clean.exists()
    with pytest.raises(UpdateError, match="No converted photo to put the overlays on"):
        commands.overlays()
    assert Path("photo.bmp").exists()  # the pattern stays


def test_test_pattern(make_commands: MakeCommands) -> None:
    commands = make_commands(image_width="300", image_height="200", horizontal="0")
    commands.pipeline.clean.write_bytes(b"clean")

    commands.test_pattern()

    with Image.open("photo.bmp") as pattern:
        assert (pattern.format, pattern.size) == ("BMP", (300, 200))
    assert Path("photo_thumb.jpg").is_file()
    assert not commands.pipeline.clean.exists()  # gets no overlays


def test_welcome(make_commands: MakeCommands) -> None:
    commands = make_commands(image_width="300", image_height="200")

    commands.welcome()

    with Image.open("photo.bmp") as screen:
        assert (screen.format, screen.size) == ("BMP", (300, 200))
    assert not commands.pipeline.clean.exists()


def test_overlays(make_commands: MakeCommands, magick: MagicMock) -> None:
    commands = make_commands()
    commands.pipeline.clean.write_bytes(b"clean")
    commands.pipeline.target.write_bytes(b"old")

    commands.overlays()

    assert commands.pipeline.target.read_bytes() == b"clean"
    magick.convert.assert_not_called()


def test_overlays_with_the_photo_info(make_commands: MakeCommands) -> None:
    commands = make_commands(
        show_photo_info="1", info_caption="1", info_font_color="black"
    )
    Image.new("RGB", (400, 200), "white").save(commands.pipeline.clean, format="BMP")
    commands.pipeline.keep_info(PhotoInfo(caption="Grandma"))

    commands.overlays()

    with Image.open(commands.pipeline.target) as shown:
        assert sum(shown.convert("L").histogram()[:128]) > 0


def test_calibrate_without_visible_area(make_commands: MakeCommands) -> None:
    with pytest.raises(UpdateError, match="No calibration pattern: the safe margins"):
        make_commands(image_width="100", safe_margin_left="100").calibrate()


# --------------------------------------------------------- temporary content

UNTIL = datetime(2030, 1, 1).astimezone()


def keep(content: Content) -> None:
    ContentFile(paths.TEMPORARY_FILE).save(content)


def test_temporary_without_content(make_commands: MakeCommands) -> None:
    with pytest.raises(UpdateError, match="No temporary content to show"):
        make_commands().temporary()


def test_temporary_image_of_a_user(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    image = add_photo(tmp_path, "temporary_original.jpg")
    keep(Content(Kind.IMAGE, UNTIL, image=str(image)))
    commands = make_commands()
    compose = MagicMock(side_effect=commands.pipeline.compose)
    commands.pipeline.compose = compose  # type: ignore[method-assign]

    commands.temporary()

    # converted like a photo: the strips of tiles, the tiles and the weather
    compose.assert_called_once()
    assert Path("temporary_photo.bmp").read_bytes() == image.read_bytes()
    assert magick.convert.call_args.args[3] is None  # no thumbnails
    assert not Path("clean_temporary_photo.bmp").exists()
    assert not Path("photo.bmp").exists()  # the photo stays


def test_temporary_picture_of_a_plugin(
    make_commands: MakeCommands, magick: MagicMock, tmp_path: Path
) -> None:
    image = add_photo(tmp_path, "temporary_original.jpg")
    keep(Content(Kind.IMAGE, UNTIL, image=str(image), owner="spotify_ePiframe"))

    make_commands().temporary()

    assert Path("temporary_photo.bmp").read_bytes() == image.read_bytes()
    settings = magick.convert.call_args.args[2]
    assert magick.convert.call_args.args[3] is None  # no thumbnails
    assert settings.margins == SafeMargins()  # the whole display, no strips
    assert not Path("photo.bmp").exists()  # the photo stays


@pytest.mark.parametrize("clean", [True, False])
def test_temporary_message(make_commands: MakeCommands, clean: bool) -> None:
    commands = make_commands(image_width="100", image_height="60")
    base = commands.pipeline.clean if clean else commands.pipeline.target
    Image.new("1", (100, 60), 1).save(base)
    keep(Content(Kind.MESSAGE, UNTIL, "Hi", Layout.SCREEN))

    commands.temporary()

    with Image.open("temporary_photo.bmp") as picture:
        assert picture.mode == "1"
        assert picture.size == (100, 60)
        assert picture.convert("L").getextrema() == (0, 255)
    with Image.open(base) as photo:
        assert photo.convert("L").getextrema() == (255, 255)  # untouched


def test_temporary_message_without_a_photo(make_commands: MakeCommands) -> None:
    keep(Content(Kind.MESSAGE, UNTIL, "Hi"))

    with pytest.raises(UpdateError, match=re.escape("No file: photo.bmp!")):
        make_commands().temporary()
