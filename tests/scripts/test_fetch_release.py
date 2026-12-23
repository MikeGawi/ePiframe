import hashlib
import json
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts import fetch_release
from scripts.fetch_release import Missing, Problem, choose, deb_version, main

DOWNLOADS = "https://example.com/download"


def release(tag: str, *names: str, pre: bool = False) -> dict[str, object]:
    return {
        "tag_name": tag,
        "prerelease": pre,
        "assets": [
            {"name": name, "browser_download_url": f"{DOWNLOADS}/{tag}/{name}"}
            for name in names
        ],
    }


PACKAGE_26 = b"package 2.6.0"
RELEASES = [
    release("v2.7.0-alpha.1", "epiframe_2.7.0~a1_armhf.deb", "SHA256SUMS", pre=True),
    release(
        "v2.6.0", "epiframe_2.6.0_armhf.deb", "epiframe_2.6.0_arm64.deb", "SHA256SUMS"
    ),
    release("v2.5.0", "epiframe_2.5.0_armhf.deb", "SHA256SUMS"),
    release("v2.4.0", "epiframe_2.4.0_armhf.deb"),  # before the sums
]


class GitHub:
    """The releases and their files; ``files`` may be changed by a test."""

    def __init__(self) -> None:
        digest = hashlib.sha256(PACKAGE_26).hexdigest()
        self.files: dict[str, bytes] = {
            f"{fetch_release.RELEASES_URL}?per_page=100": json.dumps(RELEASES).encode(),
            f"{DOWNLOADS}/v2.6.0/SHA256SUMS": (
                f"{'0' * 64}  epiframe_2.6.0_arm64.deb\n"
                f"{digest} *epiframe_2.6.0_armhf.deb\n"
            ).encode(),
            f"{DOWNLOADS}/v2.6.0/epiframe_2.6.0_armhf.deb": PACKAGE_26,
            f"{DOWNLOADS}/v2.6.0/epiframe_2.6.0_arm64.deb": b"broken",
        }
        self.asked: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.asked.append(url)
        return self.files[url]


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("v2.5.0", "2.5.0"),
        ("v2.0.0-alpha.4", "2.0.0~a4"),
        ("v2.1.0-beta2", "2.1.0~b2"),
        ("v2.2.0-rc.1", "2.2.0~rc1"),
    ],
)
def test_deb_version(tag: str, version: str) -> None:
    assert deb_version(tag) == version


@pytest.mark.parametrize(
    ("options", "tag"),
    [
        ({}, "v2.6.0"),
        ({"pre": True}, "v2.7.0-alpha.1"),
        ({"tag": "v2.5.0"}, "v2.5.0"),
        ({"version": "2.5.0"}, "v2.5.0"),
    ],
)
def test_choose(options: dict[str, str], tag: str) -> None:
    assert choose(RELEASES, "armhf", **options).tag == tag  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("arch", "options"),
    [
        ("amd64", {}),  # no package for it in the newest release
        ("armhf", {"tag": "v2.4.0"}),  # no sums
        ("armhf", {"version": "2.4.0"}),
        ("armhf", {"tag": "v9.9.9"}),
    ],
)
def test_nothing_to_choose(arch: str, options: dict[str, str]) -> None:
    with pytest.raises(Missing):
        choose(RELEASES, arch, **options)  # type: ignore[arg-type]


def test_download(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    github = GitHub()

    assert main([str(tmp_path), "armhf"], github) == 0

    path = tmp_path / "epiframe_2.6.0_armhf.deb"
    assert capsys.readouterr().out == f"2.6.0 {path}\n"
    assert path.read_bytes() == PACKAGE_26
    assert not list(tmp_path.glob("*.part"))
    # there already: only checked
    github.asked.clear()
    assert main([str(tmp_path), "armhf", "--tag", "v2.6.0"], github) == 0
    assert not any(url.endswith(".deb") for url in github.asked)


def test_a_damaged_file_is_downloaded_again(tmp_path: Path) -> None:
    (tmp_path / "epiframe_2.6.0_armhf.deb").write_bytes(b"half")

    assert main([str(tmp_path), "armhf"], GitHub()) == 0
    assert (tmp_path / "epiframe_2.6.0_armhf.deb").read_bytes() == PACKAGE_26


def test_wrong_package_is_not_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path), "arm64"], GitHub()) == 1

    assert "doesn't match SHA256SUMS of v2.6.0: not used" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_package_missing_in_the_sums(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    github = GitHub()
    github.files[f"{DOWNLOADS}/v2.6.0/SHA256SUMS"] = b"\n"

    assert main([str(tmp_path), "armhf"], github) == 1
    assert "epiframe_2.6.0_armhf.deb is not in SHA256SUMS" in capsys.readouterr().err


def test_not_found(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path), "armhf", "--version", "2.4.0"], GitHub()) == 2
    assert "No checked package of 2.4.0 for armhf" in capsys.readouterr().err


def test_fetch_tries_again() -> None:
    answer = MagicMock()
    answer.__enter__.return_value.read.return_value = b"data"
    failure = urllib.error.URLError("busy")
    with (
        patch("urllib.request.urlopen", side_effect=[failure, answer]) as urlopen,
        patch("time.sleep") as sleep,
    ):
        assert fetch_release.fetch("https://example.com/x") == b"data"

    assert urlopen.call_count == 2
    sleep.assert_called_once_with(fetch_release.PAUSE)


def test_fetch_gives_up() -> None:
    with (
        patch("urllib.request.urlopen", side_effect=TimeoutError("slow")),
        patch("time.sleep"),
        pytest.raises(Problem, match=r"Can't download https://example\.com/x: slow"),
    ):
        fetch_release.fetch("https://example.com/x")


def test_main_of_the_command_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("sys.argv", ["fetch_release.py", str(tmp_path), "armhf"])
    with patch.object(fetch_release, "fetch", GitHub()):
        assert main() == 0
