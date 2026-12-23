"""The HTTPS WebUI (``[Web interface]->web_https``): the server and the redirect.

The TLS handshake of each connection runs in the thread of the connection, with
a time limit: werkzeug's own TLS does it while accepting, where one client that
never finishes it holds up the whole WebUI. ``web_port`` then serves only a
redirect to the same address over HTTPS: ``307``, so the method and the body stay,
and temporary and not cached, so the browser asks again after HTTPS is turned
off (it keeps a ``308`` for good and opens nothing then).
"""

import socket
import ssl
from collections.abc import Callable, Iterable
from typing import Any

from werkzeug.serving import ThreadedWSGIServer
from werkzeug.wrappers import Request, Response

from epiframe.core.logs import get_logger

HANDSHAKE_TIMEOUT = 15  # seconds
HTTPS_PORT = 443
WsgiApp = Callable[[dict[str, Any], Callable[..., Any]], Iterable[bytes]]

log = get_logger("web")


class TlsServer(ThreadedWSGIServer):
    """A threaded werkzeug server with the TLS of :data:`tls` (``https`` in the
    WSGI environment)."""

    def __init__(
        self, host: str, port: int, app: WsgiApp, tls: ssl.SSLContext, fd: int
    ) -> None:
        super().__init__(host, port, app, fd=fd)
        self.tls = tls
        self.ssl_context = tls  # werkzeug: the scheme and the TLS errors

    def get_request(self) -> tuple[Any, Any]:
        connection, address = self.socket.accept()  # plain: nothing waits here
        wrapped = self.tls.wrap_socket(
            connection, server_side=True, do_handshake_on_connect=False
        )
        return wrapped, address

    def finish_request(self, request: Any, client_address: Any) -> None:
        request.settimeout(HANDSHAKE_TIMEOUT)
        try:
            request.do_handshake()
        except (OSError, ValueError) as error:  # ssl.SSLError is an OSError
            log.debug(f"No TLS with {client_address[0]}: {error}")
            return
        request.settimeout(None)
        super().finish_request(request, client_address)


def redirect_app(https_port: int) -> WsgiApp:
    """Sends every request to the same address over HTTPS on ``https_port``."""

    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Any:
        request = Request(environ)
        target = https_url(request.host, https_port, request.full_path)
        headers = {"Location": target, "Cache-Control": "no-store"}
        return Response(status=307, headers=headers)(environ, start_response)

    return app


def https_url(host: str, port: int, path: str) -> str:
    """``host`` (from the ``Host`` header, maybe with a port) over HTTPS."""
    name = _without_port(host) or socket.gethostname()
    port_text = "" if port == HTTPS_PORT else f":{port}"
    return f"https://{name}{port_text}{path.removesuffix('?')}"


def _without_port(host: str) -> str:
    if host.startswith("["):  # [IPv6]:port
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host
