"""The certificate of the HTTPS WebUI (``[Web interface]->web_https``).

Without one of the user's own (``web_certificate`` / ``web_certificate_key``) the
frame makes a self-signed one in its data folder (``paths.WEB_CERTIFICATE_FILE``,
the key ``paths.WEB_KEY_FILE`` readable only by the service user): an EC P-256 key
(quick even on a Pi Zero) for the name of the frame, ``<name>.local``,
``localhost`` and its addresses. It is valid for :data:`VALID_DAYS` days (the most
Apple devices take) and made again :data:`RENEW_DAYS` days before it ends, or when
it can't be read. The browser can't check it: its SHA-256 fingerprint
(:func:`fingerprint`, on the Diagnostics page, by ``epiframe doctor`` and on the
welcome screen) shows that it is the one of the frame.
"""

import datetime
import ipaddress
import os
import socket
import ssl
import threading
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from epiframe.config import paths
from epiframe.config.property import ValueSource
from epiframe.core.files import write_bytes_atomic
from epiframe.core.logs import get_logger
from epiframe.core.network import network_address

VALID_DAYS = 825
RENEW_DAYS = 30
NAME = "ePiframe"
FINGERPRINT_SHORT = 8  # bytes of the fingerprint on the welcome screen

log = get_logger("web")
_making = threading.Lock()  # the service threads may ask at the same time


@dataclass(frozen=True)
class Certificate:
    """The files of the certificate the WebUI uses; ``own``: of the user."""

    certificate: Path
    key: Path
    own: bool


def configured(config: ValueSource) -> Certificate:
    """The certificate of the user, if set, else the self-signed one (made if
    needed; it isn't checked here, see :func:`context`)."""
    own = config.get("web_certificate")
    if own:
        return Certificate(Path(own), Path(config.get("web_certificate_key")), True)
    return self_signed()


def self_signed(now: datetime.datetime | None = None) -> Certificate:
    """The self-signed certificate of the frame, made again when it ends soon or
    can't be read."""
    files = Certificate(
        Path(paths.WEB_CERTIFICATE_FILE), Path(paths.WEB_KEY_FILE), own=False
    )
    with _making:
        current = now or datetime.datetime.now(datetime.UTC)
        ends = valid_until(files.certificate)
        if (
            ends is None
            or not files.key.is_file()
            or ends - current < _days(RENEW_DAYS)
        ):
            _make(files, current)
    return files


def _days(days: int) -> datetime.timedelta:
    return datetime.timedelta(days=days)


def names() -> tuple[list[str], list[str]]:
    """The host names and the addresses the self-signed certificate is for."""
    host = socket.gethostname()
    addresses = ["127.0.0.1", "::1", *filter(None, [network_address()])]
    return [host, f"{host}.local", "localhost"], addresses


def _make(files: Certificate, now: datetime.datetime) -> None:
    hosts, addresses = names()
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, hosts[0]),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, NAME),
        ]
    )
    alternative = [x509.DNSName(name) for name in hosts] + [
        x509.IPAddress(ipaddress.ip_address(address)) for address in addresses
    ]
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _days(1))  # a clock a bit behind
        .not_valid_after(now + _days(VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(alternative), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    write_bytes_atomic(files.key, private)  # a new file: only the service user
    os.chmod(files.key, 0o600)
    write_bytes_atomic(
        files.certificate, certificate.public_bytes(serialization.Encoding.PEM)
    )
    os.chmod(files.certificate, 0o644)
    log.info(f"Made the self-signed WebUI certificate, SHA-256 {_hex(certificate)}")


def _load(path: Path) -> x509.Certificate | None:
    try:
        return x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return None


def valid_until(path: Path) -> datetime.datetime | None:
    """When the (first) certificate of ``path`` ends; ``None``: can't be read."""
    certificate = _load(path)
    return None if certificate is None else certificate.not_valid_after_utc


def fingerprint(path: Path) -> str | None:
    """The SHA-256 fingerprint of the certificate, as browsers show it
    (``AB:CD:...``); ``None``: can't be read."""
    certificate = _load(path)
    return None if certificate is None else _hex(certificate)


def short(fingerprint_text: str) -> str:
    """The start of a fingerprint, enough to compare by eye."""
    return ":".join(fingerprint_text.split(":")[:FINGERPRINT_SHORT]) + "..."


def _hex(certificate: x509.Certificate) -> str:
    return certificate.fingerprint(hashes.SHA256()).hex(":").upper()


def context(files: Certificate) -> ssl.SSLContext:
    """The TLS settings of the server (TLS 1.2 or newer); raises ``OSError`` or
    ``ssl.SSLError`` when the files can't be used."""
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(files.certificate, files.key)
    return tls


def server_context(config: ValueSource) -> ssl.SSLContext:
    """The TLS settings of the WebUI. An own certificate that can't be used (a
    wrong path, no rights to read the key, not the key of the certificate) is
    logged and the self-signed one is used, so that the WebUI stays reachable."""
    files = configured(config)
    try:
        return context(files)
    except OSError as problem:  # ssl.SSLError is an OSError
        if not files.own:
            raise
        log.error(
            f"Can't use the WebUI certificate {files.certificate} with the key"
            f" {files.key}: {problem}; the self-signed one is used"
        )
        return context(self_signed())
