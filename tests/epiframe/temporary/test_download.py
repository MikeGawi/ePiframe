import io
from pathlib import Path
from typing import Any

import pytest
import requests
import requests_mock
from PIL import Image

from epiframe.temporary import download
from epiframe.temporary.download import DownloadError, download_image

URL = "http://homeassistant.local:8123/local/doorbell.jpg"


def image_bytes(image_format: str) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(data, image_format)
    return data.getvalue()


@pytest.fixture
def web() -> Any:
    with requests_mock.Mocker() as mock:
        yield mock


@pytest.mark.parametrize(
    ("image_format", "extension"),
    [
        ("JPEG", "jpg"),
        ("PNG", "png"),
        ("GIF", "gif"),
        ("WEBP", "webp"),
        ("BMP", "bmp"),
    ],
)
def test_download(tmp_path: Path, web: Any, image_format: str, extension: str) -> None:
    (tmp_path / "temporary_original.png").write_bytes(b"old")
    data = image_bytes(image_format)
    web.get(URL, content=data)

    file = download_image(URL, tmp_path)

    assert file == tmp_path / f"temporary_original.{extension}"
    assert file.read_bytes() == data
    assert sorted(path.name for path in tmp_path.iterdir()) == [file.name]


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://host/a.jpg", "http://", "doorbell.jpg"]
)
def test_only_web_addresses(tmp_path: Path, url: str) -> None:
    with pytest.raises(DownloadError, match="Not an http or https address"):
        download_image(url, tmp_path)


def test_too_big(tmp_path: Path, web: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(download, "MAX_BYTES", 100)
    monkeypatch.setattr(download, "CHUNK", 64)
    web.get(URL, content=image_bytes("PNG") + b"0" * 200)

    with pytest.raises(DownloadError, match="bigger than"):
        download_image(URL, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_http_error(tmp_path: Path, web: Any) -> None:
    web.get(URL, status_code=404)

    with pytest.raises(DownloadError, match="Can't download the image: 404"):
        download_image(URL, tmp_path)


def test_no_connection(tmp_path: Path, web: Any) -> None:
    web.get(URL, exc=requests.ConnectionError("refused"))

    with pytest.raises(DownloadError, match="Can't download the image: refused"):
        download_image(URL, tmp_path)


def test_not_an_image(tmp_path: Path, web: Any) -> None:
    web.get(URL, content=b"<html>login</html>")

    with pytest.raises(DownloadError, match="Not an image"):
        download_image(URL, tmp_path)


def test_unsupported_image(tmp_path: Path, web: Any) -> None:
    web.get(URL, content=image_bytes("TIFF"))

    with pytest.raises(DownloadError, match="Unsupported image type: TIFF"):
        download_image(URL, tmp_path)
