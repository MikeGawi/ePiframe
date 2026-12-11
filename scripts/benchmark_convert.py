#!/usr/bin/env python3
"""Benchmark the ImageMagick photo conversion and the ideas to make it faster.

Run it on the target device (Raspberry Pi Zero) with the project environment and
a few typical JPEG photos, with nothing else running (stop the service first)::

    sudo systemctl stop ePiframe
    ~/ePiframe/.venv/bin/python benchmark_convert.py photo.jpg other.jpg

For every photo it prints the time (the best of ``--runs``) and the peak memory of
each step as ePiframe does it today ("now") and of its faster candidates.
``--output FOLDER`` keeps the converted pictures, to compare their look.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from epiframe.processing.imagemagick import (
    CONVERT_OPTIONS,
    FIRST_FRAME,
    ConvertSettings,
    ImageMagick,
    convert_arguments,
)

# Starts the command from a small process and prints its time and peak memory: on
# Linux a child's peak includes the memory of the process that started it, and this
# script (Pillow, ePiframe) is bigger than some of the steps.
MEASURE = """
import os, sys, time
started = time.perf_counter()
silent = [(os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0)]
pid = os.posix_spawnp(sys.argv[1], sys.argv[1:], os.environ, file_actions=silent)
_, status, usage = os.wait4(pid, 0)
print(time.perf_counter() - started, usage.ru_maxrss)
sys.exit(os.waitstatus_to_exitcode(status) != 0)
"""
BACKGROUNDS = ("white", "crop", "photo")
BLUR = "32x20"  # the tiny picture scaled up to the blurred background
DITHER = ("-dither", "FloydSteinberg", "-remap", "pattern:gray50", "-type", "bilevel")


@dataclass(frozen=True)
class Step:
    name: str
    arguments: list[str]


@dataclass(frozen=True)
class Result:
    name: str
    seconds: float
    memory: float | None = None  # MB, None = not measured


def measure(step: Step, binary: str, runs: int) -> Result:
    """The best time and the highest peak memory of ``runs`` runs."""
    command = [sys.executable, "-I", "-S", "-c", MEASURE, binary, *step.arguments]
    seconds, memory = [], []
    for _ in range(runs):
        done = subprocess.run(  # noqa: S603 (no shell, the steps below)
            command, capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise SystemExit(f"{step.name}: {done.stderr.strip()}")
        elapsed, peak = done.stdout.split()
        seconds.append(float(elapsed))
        memory.append(int(peak) / 1024)
    return Result(step.name, min(seconds), max(memory))


def decoding(photo: str, size: str) -> list[Step]:
    """Reading the photo: its details (3 times per photo change) and its pixels."""
    info = ["-format", "%w,%h", "info:"]
    hint = ["-define", f"jpeg:size={size}"]
    return [
        Step("details, now", [photo, *info]),
        Step("details, -ping", ["-ping", photo, *info]),
        Step("decode, now", [photo, "NULL:"]),
        Step("decode, size hint", [*hint, photo, "NULL:"]),
        Step("decode, hint, -sample", [*hint, photo, "-sample", size, "NULL:"]),
        Step("decode, hint, -resize", [*hint, photo, "-resize", size, "NULL:"]),
        Step("decode, hint, -thumbnail", [*hint, photo, "-thumbnail", size, "NULL:"]),
    ]


def conversions(
    photo: str, settings: ConvertSettings, original: tuple[int, int], folder: Path
) -> list[Step]:
    """Whole conversions (no thumbnails): today's arguments, then with a hint."""
    width, height = settings.width, settings.height
    steps = []
    for background in BACKGROUNDS:
        chosen = ConvertSettings(width, height, background=background)
        now = str(folder / f"{background}-now.bmp")
        hinted = str(folder / f"{background}-hint.bmp")
        hint = ["-define", f"jpeg:size={settings.size}"]
        steps += [
            Step(
                f"convert {background}, now",
                convert_arguments(photo, now, chosen, original),
            ),
            Step(
                f"convert {background}, hint",
                [*hint, *convert_arguments(photo, hinted, chosen, original)],
            ),
        ]
    return steps


def smooth_background(
    photo: str, size: str, folder: Path, threads: Sequence[int]
) -> list[Step]:
    """The candidate conversion: hinted decode, ``-resize``, a smooth background."""
    return [
        Step(
            f"convert photo, smooth, {count} thr.",
            [
                *("-limit", "thread", str(count), "-define", f"jpeg:size={size}"),
                *(photo, "-auto-orient", "(", "-clone", "0", "-thumbnail", f"{BLUR}^"),
                *("-gravity", "center", "-extent", BLUR, "-filter", "Gaussian"),
                *("-resize", f"{size}!", ")", "(", "-clone", "0", "-resize", size),
                *(")", "-delete", "0", "-gravity", "center", "-compose", "over"),
                *("-composite", *DITHER, str(folder / f"photo-smooth-{count}.bmp")),
            ],
        )
        for count in threads
    ]


def presets(picture: str, settings: ConvertSettings, folder: Path) -> list[Step]:
    """Every black & white preset on ``picture`` that has the display's size."""
    size = (settings.width, settings.height)
    steps = [
        Step(
            f"preset {option}, now",
            convert_arguments(
                picture,
                str(folder / f"preset-{option}.bmp"),
                ConvertSettings(*size, option=option),
                size,
            ),
        )
        for option in CONVERT_OPTIONS
    ]
    # -type bilevel reduces the colors once more, with dithering unless +dither: a
    # second pass and a 128 MB color table. -remap alone leaves two colors already.
    gray = ["-colorspace", "Gray"]
    once = ["+dither", "-type", "bilevel"]
    cheaper = {
        "remap": ["-dither", "FloydSteinberg", "-remap", "pattern:gray50"],
        "threshold": [*gray, "-threshold", "50%", *once],
        "ordered": [*gray, "-ordered-dither", "o4x4", *once],
    }
    return steps + [
        Step(
            f"{name}, colors reduced once",
            [picture, *arguments, str(folder / f"preset-once-{name}.bmp")],
        )
        for name, arguments in cheaper.items()
    ]


def pillow_dither(picture: Path, folder: Path, runs: int) -> Result:
    """Floyd-Steinberg of Pillow, which the update process has loaded anyway."""
    seconds = []
    with Image.open(picture) as image:
        gray = image.convert("L")
    for _ in range(runs):
        started = time.perf_counter()
        gray.convert("1").save(folder / "preset-pillow.bmp")
        seconds.append(time.perf_counter() - started)
    return Result("Pillow Floyd-Steinberg", min(seconds))


def benchmark(
    photo: Path, settings: ConvertSettings, magick: ImageMagick, folder: Path, runs: int
) -> list[Result]:
    folder.mkdir(parents=True, exist_ok=True)
    source = str(photo) + FIRST_FRAME
    original = magick.size(str(photo))
    # the same picture of the display's size for all the presets
    picture = folder / "scaled.png"
    fill = ["-resize", f"{settings.size}^", "-gravity", "center"]
    magick.run([source, *fill, "-extent", settings.size, str(picture)])
    steps = [
        *decoding(source, settings.size),
        *conversions(source, settings, original, folder),
        *smooth_background(
            source, settings.size, folder, sorted({1, os.cpu_count() or 1})
        ),
        *presets(str(picture), settings, folder),
    ]
    results = [measure(step, magick.binary, runs) for step in steps]
    return [*results, pillow_dither(picture, folder, runs)]


def report(results: Sequence[Result]) -> str:
    return "\n".join(
        f"{result.name:<32}{result.seconds:>8.2f} s"
        + ("" if result.memory is None else f"{result.memory:>8.0f} MB")
        for result in results
    )


def display_size(text: str) -> tuple[int, int]:
    """``800x480`` as numbers (an argument type: ValueError = a usage error)."""
    width, height = (int(value) for value in text.split("x"))
    return width, height


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("photos", type=Path, nargs="+", help="JPEG photos")
    parser.add_argument("--size", type=display_size, default=(800, 480))
    parser.add_argument("--binary", default="/usr/bin/convert")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path, help="keep the converted pictures here")
    arguments = parser.parse_args(argv)
    magick = ImageMagick(arguments.binary)
    settings = ConvertSettings(*arguments.size)
    print(magick.run(["-version"]).partition("\n")[0])
    print(f"{os.cpu_count()} cores, display {settings.size}, {arguments.runs} runs")
    with tempfile.TemporaryDirectory() as temporary:
        output = arguments.output or Path(temporary)
        for photo in arguments.photos:
            results = benchmark(
                photo, settings, magick, output / photo.stem, arguments.runs
            )
            print(f"\n{photo.name}\n{report(results)}", flush=True)


if __name__ == "__main__":  # pragma: no cover
    main()
