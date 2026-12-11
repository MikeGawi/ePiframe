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
        "  info:) printf 120,60 ;;\n"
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


def test_conversions_compare_today_with_the_hint(tmp_path: Path) -> None:
    now, hinted = benchmark.conversions("a.jpg[0]", SETTINGS, (120, 60), tmp_path)[:2]

    assert hinted.arguments[:2] == ["-define", "jpeg:size=80x48"]
    # only the hint and the target file differ
    replaced = [value.replace("-hint.", "-now.") for value in hinted.arguments[2:]]
    assert replaced == now.arguments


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
    assert "\na.jpg\ndetails, now" in text
    assert "\nb.jpg\ndetails, now" in text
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

    assert "convert photo, smooth" in capsys.readouterr().out
    pictures = sorted((output / "photo").glob("*.bmp"))
    assert len(pictures) >= 16
    for picture in pictures:
        with Image.open(picture) as image:
            assert (image.size, image.mode) == ((80, 48), "1"), picture.name
