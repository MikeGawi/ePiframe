"""Network helpers: connectivity check, IP address validation and file download."""

import ipaddress
import os
import socket
import tempfile
from pathlib import Path

import requests

CHUNK_SIZE = 64 * 1024
# answers with an empty page (HTTP 204), made for connection checks
CONNECTIVITY_URL = "https://connectivitycheck.gstatic.com/generate_204"
CONNECTIVITY_TIMEOUT = 10  # seconds
ANY_ADDRESSES = ("0.0.0.0", "::")  # noqa: S104 (all interfaces, on purpose)


def check_internet(url: str, timeout: float) -> str | None:
    """Return ``None`` if ``url`` answers, otherwise the error message.

    Any HTTP response counts as "connected"; only request failures (DNS, refused
    connection, timeout, ...) are reported.
    """
    try:
        requests.get(url, timeout=timeout)
    except requests.RequestException as exception:
        return str(exception)
    return None


def network_address() -> str | None:
    """The IPv4 address of the default route (nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1, never routed anywhere
            return str(probe.getsockname()[0])
    except OSError:
        return None


def url(host: str, port: int, scheme: str = "http") -> str:
    name = f"[{host}]" if ":" in host else host
    return f"{scheme}://{name}:{port}/"


def validate_ip(value: str) -> None:
    """Raise ``ValueError`` if ``value`` is not an IPv4 or IPv6 address."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("Not a valid IP address!") from None


def download_file(
    url: str,
    destination: str | os.PathLike[str],
    timeout: float,
    session: requests.Session | None = None,
) -> Path:
    """Download ``url`` to ``destination`` and return its path.

    The body is streamed into a temporary file next to ``destination`` that is
    renamed only when the download is complete, so an interrupted download never
    leaves a truncated file behind. ``session`` allows authenticated requests (e.g.
    google-auth's ``AuthorizedSession``). Raises ``requests.HTTPError`` for error
    responses and any other ``requests.RequestException`` on failure.
    """
    target = Path(destination)
    get = session.get if session else requests.get
    with get(url, stream=True, timeout=timeout) as response:
        response.raise_for_status()
        handle, temporary = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}."
        )
        try:
            with os.fdopen(handle, "wb") as file:
                for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                    file.write(chunk)
            os.replace(temporary, target)
        except BaseException:
            os.remove(temporary)
            raise
    return target


# the entries check_https gets, in its order
HTTPS_ENTRIES = (
    "web_https",
    "web_certificate",
    "web_certificate_key",
    "web_port",
    "web_https_port",
)


def check_https(values: list[str]) -> None:
    """``web_https``, ``web_certificate``, ``web_certificate_key``, ``web_port``,
    ``web_https_port``: the certificate and its key go together, the ports differ."""
    https, certificate, key, port, https_port = values
    if https != "1":
        return
    if bool(certificate) != bool(key):
        raise ValueError("web_certificate and web_certificate_key are set together")
    if port == https_port:
        raise ValueError("web_https_port must differ from web_port (it redirects)")
