import datetime
import hashlib
import ipaddress
import logging
import ssl
import stat
from pathlib import Path
from unittest.mock import patch

import pytest
from cryptography import x509

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core import certificate
from epiframe.core.certificate import Certificate

NOW = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture(autouse=True)
def frame_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("socket.gethostname", lambda: "frame")
    monkeypatch.setattr(certificate, "network_address", lambda: "192.168.1.20")


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)
    return ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)


def loaded(path: Path) -> x509.Certificate:
    return x509.load_pem_x509_certificate(path.read_bytes())


def test_self_signed() -> None:
    files = certificate.self_signed(NOW)

    assert files == Certificate(
        Path(paths.WEB_CERTIFICATE_FILE), Path(paths.WEB_KEY_FILE), own=False
    )
    assert stat.S_IMODE(files.key.stat().st_mode) == 0o600
    assert stat.S_IMODE(files.certificate.stat().st_mode) == 0o644
    made = loaded(files.certificate)
    names = made.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    assert names.value.get_values_for_type(x509.DNSName) == [
        "frame",
        "frame.local",
        "localhost",
    ]
    assert names.value.get_values_for_type(x509.IPAddress) == [
        ipaddress.ip_address(address)
        for address in ("127.0.0.1", "::1", "192.168.1.20")
    ]
    assert made.not_valid_after_utc == NOW + datetime.timedelta(days=825)
    certificate.context(files)  # the key is the one of the certificate


def test_self_signed_is_kept() -> None:
    first = certificate.fingerprint(certificate.self_signed(NOW).certificate)
    later = NOW + datetime.timedelta(days=700)

    assert certificate.fingerprint(certificate.self_signed(later).certificate) == first


@pytest.mark.parametrize("change", ["ends", "no key", "broken"])
def test_self_signed_is_made_again(change: str) -> None:
    files = certificate.self_signed(NOW)
    first = certificate.fingerprint(files.certificate)
    when = NOW
    if change == "ends":
        when = NOW + datetime.timedelta(days=800)
    elif change == "no key":
        files.key.unlink()
    else:
        files.certificate.write_text("not a certificate")

    assert certificate.fingerprint(certificate.self_signed(when).certificate) != first


def test_fingerprint(tmp_path: Path) -> None:
    files = certificate.self_signed(NOW)
    found = certificate.fingerprint(files.certificate)

    assert found is not None
    der = ssl.PEM_cert_to_DER_cert(files.certificate.read_text())
    assert found.replace(":", "") == hashlib.sha256(der).hexdigest().upper()
    assert certificate.short(found) == found[: 8 * 3 - 1] + "..."
    assert certificate.fingerprint(tmp_path / "none.pem") is None
    assert certificate.valid_until(tmp_path / "none.pem") is None


def test_configured(config: ConfigManager) -> None:
    assert not certificate.configured(config).own
    config.set("web_certificate", "/etc/ssl/frame.pem")
    config.set("web_certificate_key", "/etc/ssl/frame.key")

    assert certificate.configured(config) == Certificate(
        Path("/etc/ssl/frame.pem"), Path("/etc/ssl/frame.key"), own=True
    )


def test_server_context_of_an_own_certificate(
    config: ConfigManager, tmp_path: Path
) -> None:
    own = certificate.self_signed(NOW)
    moved = Certificate(tmp_path / "own.pem", tmp_path / "own.key", own=True)
    own.certificate.rename(moved.certificate)
    own.key.rename(moved.key)
    config.set("web_certificate", str(moved.certificate))
    config.set("web_certificate_key", str(moved.key))

    with patch.object(certificate, "context", wraps=certificate.context) as used:
        certificate.server_context(config)

    used.assert_called_once_with(moved)


def test_unusable_own_certificate(
    config: ConfigManager, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config.set("web_certificate", str(tmp_path / "none.pem"))
    config.set("web_certificate_key", str(tmp_path / "none.key"))

    with caplog.at_level(logging.ERROR):
        assert isinstance(certificate.server_context(config), ssl.SSLContext)

    assert "Can't use the WebUI certificate" in caplog.text
    assert "the self-signed one is used" in caplog.text
    assert Path(paths.WEB_CERTIFICATE_FILE).is_file()


def test_unusable_self_signed(config: ConfigManager) -> None:
    with (
        patch.object(certificate, "context", side_effect=ssl.SSLError("bad")),
        pytest.raises(ssl.SSLError),
    ):
        certificate.server_context(config)
