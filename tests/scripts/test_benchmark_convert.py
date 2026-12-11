import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

from epiframe.processing.imagemagick import ConvertSettings
from scripts import benchmark_convert as benchmark

SETTINGS = ConvertSettings(80, 48)
CONVERT = shutil.which("convert")


def fake_convert(folder: Path) -> Path:
    """A ``convert`` that knows the size of any photo and "writes" scaled.png."""
    tool = folder / "convert"
    picture = folder / "picture.png"
    Image.new("RGB", (80, 48), "gray").save(picture)
    tool.write_text(
        "#!/bin/sh\n"
        "for last; do :; done\n"
        'case "$last" in\n'
        "  -version) echo 'Version: Fake 1'; echo more ;;\n"
        "  info:) printf 120,60,Undefined ;;\n"
        f'  */scaled.png) cp "{picture}" "$last" ;;\n'
        "esac\n"
    )
    tool.chmod(0o755)
    return tool


def test_measure() -> None:
    step = benchmark.Step("python", ["-S", "-c", "print('no newline', end='')"])

    result = benchmark.measure(step, sys.executable, 2)

    assert result.name == "python"
    assert result.seconds > 0
    assert result.memory is not None
    assert result.memory > 1


def test_measure_failed_step() -> None:
    step = benchmark.Step("broken", ["-S", "-c", "raise SystemExit('no such photo')"])

    with pytest.raises(SystemExit, match="broken: no such photo"):
        benchmark.measure(step, sys.executable, 1)


def test_conversions_of_every_background(tmp_path: Path) -> None:
    steps = benchmark.conversions("a.jpg[0]", SETTINGS, (120, 60), tmp_path)

    assert [step.name for step in steps] == [
        "convert, background white",
        "convert, background crop",
        "convert, background photo",
    ]
    assert "-crop" in steps[2].arguments


def test_report() -> None:
    lines = benchmark.report(
        [benchmark.Result("decode", 1.234, 85.4), benchmark.Result("Pillow", 0.1)]
    ).splitlines()

    assert [line.split() for line in lines] == [
        ["decode", "1.23", "s", "85", "MB"],
        ["Pillow", "0.10", "s"],
    ]


def test_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "pictures"

    benchmark.main(
        [
            *("a.jpg", "b.jpg", "--size", "80x48", "--runs", "1"),
            *("--binary", str(fake_convert(tmp_path)), "--output", str(output)),
        ]
    )

    text = capsys.readouterr().out
    assert text.startswith("Version: Fake 1\n")
    assert "display 80x48, 1 runs" in text
    assert "\na.jpg\ndetails, whole photo" in text
    assert "\nb.jpg\ndetails, whole photo" in text
    assert (output / "a" / "preset-pillow.bmp").exists()


def test_wrong_size(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        benchmark.main(["a.jpg", "--size", "800"])

    assert "--size" in capsys.readouterr().err


@pytest.mark.skipif(CONVERT is None, reason="ImageMagick is not installed")
def test_real_conversions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    photo = tmp_path / "photo.jpg"
    Image.linear_gradient("L").resize((320, 160)).convert("RGB").save(photo)
    output = tmp_path / "pictures"

    benchmark.main(
        [
            *(str(photo), "--size", "80x48", "--runs", "1"),
            *("--binary", str(CONVERT), "--output", str(output)),
        ]
    )

    assert "convert, background photo" in capsys.readouterr().out
    pictures = sorted((output / "photo").glob("*.bmp"))
    assert len(pictures) >= 10
    for picture in pictures:
        with Image.open(picture) as image:
            assert (image.size, image.mode) == ((80, 48), "1"), picture.name
