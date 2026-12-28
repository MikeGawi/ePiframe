"""The temporary Google Drive setup server (``epiframe setup-drive --web``).

For the time right after the install, before the WebUI or its users are set
up: the key file is uploaded from the browser of another computer (no ``scp``,
no pasting JSON over SSH). The page is the one of the WebUI
(:mod:`epiframe.web.drive_setup`) on a small app of its own:

- a free unprivileged port of the LAN, no ``sudo``;
- a one-time link with a random token printed in the console: its first visit
  puts the token into the session cookie, everything else gets ``403``;
- it stops by itself after the settings are saved, after :data:`TIMEOUT`
  or on Ctrl+C; the console shows the progress.
"""

import logging
import secrets
import socket
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

from flask import Flask, abort, redirect, request, session, url_for
from werkzeug.serving import BaseWSGIServer, make_server

from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.core.console import Say
from epiframe.sources.drive import Drive, DriveClient
from epiframe.web import assets
from epiframe.web.drive_setup import MAX_KEY_SIZE, DriveSetup, create_blueprint

TIMEOUT = 15 * 60  # seconds
STOP_DELAY = 1.0  # seconds after the save: its answer reaches the browser
HOST = "0.0.0.0"  # noqa: S104 (the LAN: the browser runs on another computer)
SESSION_TOKEN = "drive_setup_token"  # noqa: S105 (a session key name)
WRONG_LINK = (
    "This setup link was already used or is wrong. For a new one, run on the"
    " frame: epiframe setup-drive --web"
)
DONE_TEXT = (
    "The Google Drive source is enabled and the setup server has stopped: close"
    " this page. Test the source on the frame with: epiframe test"
)


def say_now(text: str) -> None:
    """``print`` without buffering: the link must show up at once also when the
    output is not a terminal (``ssh`` without a terminal, a log)."""
    print(text, flush=True)


def lan_address() -> str | None:
    """The IPv4 address of the default route (nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1, never reached
            return str(probe.getsockname()[0])
    except OSError:
        return None


class SetupServer:
    """The server; :meth:`run` serves until saved, timed out or Ctrl+C."""

    def __init__(
        self,
        config: ConfigBase,
        say: Say = say_now,
        connect: Callable[[str], Drive] = DriveClient.from_key_file,
        timeout: float = TIMEOUT,
        root: str | Path = paths.EPIFRAME_DIR,
    ) -> None:
        self.config = config
        self.say = say
        self.timeout = timeout
        self.token = secrets.token_urlsafe(24)
        self.used = False  # the link was opened
        self.saved = False
        self.server: BaseWSGIServer | None = None
        self.app = self._app(connect, Path(root))

    def _app(self, connect: Callable[[str], Drive], root: Path) -> Flask:
        app = Flask(__name__, root_path=str(root))  # templates/ and static/
        app.config.update(
            SECRET_KEY=secrets.token_hex(32),
            MAX_CONTENT_LENGTH=2 * MAX_KEY_SIZE,  # no photos here
            SESSION_COOKIE_SAMESITE="Lax",
        )
        DriveSetup(
            lambda: self.config,
            layout="bare.html",
            connect=connect,
            report=self.say,
            saved=self._saved,
            done_text=DONE_TEXT,
        ).install(app)
        app.register_blueprint(create_blueprint(self._guard))
        app.add_url_rule("/", "enter", self._enter)
        app.context_processor(self._template_context)
        assets.install(app)
        return app

    def _template_context(self) -> dict[str, Any]:
        return {"dark_theme": bool(self.config.getint("dark_theme"))}

    # ------------------------------------------------------------------ access

    def _known(self) -> bool:
        return secrets.compare_digest(session.get(SESSION_TOKEN, ""), self.token)

    def _guard(self) -> None:
        if not self._known():
            abort(HTTPStatus.FORBIDDEN, WRONG_LINK)

    def _enter(self) -> Any:
        """The link: its first visit lets the browser in."""
        if not self._known():
            token = request.args.get("token", "")
            if self.used or not secrets.compare_digest(token, self.token):
                abort(HTTPStatus.FORBIDDEN, WRONG_LINK)
            self.used = True
            session[SESSION_TOKEN] = self.token
            self.say("The setup page was opened in a browser.")
        return redirect(url_for("drive_setup.page"))

    # ----------------------------------------------------------------- serving

    def links(self, port: int) -> list[str]:
        hosts = [f"{socket.gethostname()}.local", lan_address()]
        return [f"http://{host}:{port}/?token={self.token}" for host in hosts if host]

    def _saved(self) -> None:
        self.saved = True
        self._stop_later(STOP_DELAY)

    def _stop_later(self, delay: float) -> threading.Timer:
        timer = threading.Timer(delay, self._stop)
        timer.daemon = True
        timer.start()
        return timer

    def _stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()

    def run(self, host: str = HOST, port: int = 0) -> int:
        """Serve; return the exit code (0 = settings saved). ``port`` 0 = free."""
        logging.getLogger("werkzeug").setLevel(logging.CRITICAL)
        self.server = make_server(host, port, self.app, threaded=True)
        until = datetime.now() + timedelta(seconds=self.timeout)
        self.say("ePiframe - Google Drive source setup in a browser (Ctrl+C to stop)")
        self.say(
            "Open this link on a computer or phone in the same network (it works"
            f" once, until {until:%H:%M}):"
        )
        for link in self.links(self.server.port):
            self.say(f"  {link}")
        timer = self._stop_later(self.timeout)
        try:
            self.server.serve_forever()
        except KeyboardInterrupt:
            self.say("\nSetup stopped, settings not saved.")
            return 1
        finally:
            timer.cancel()
            self.server.server_close()
        if not self.saved:
            self.say("The setup link has expired, settings not saved.")
            return 1
        return 0
