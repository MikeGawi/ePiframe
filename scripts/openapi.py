#!/usr/bin/env python3
"""Write the OpenAPI document of the ePiframe REST API to a file.

The document is the one a frame serves at ``/api/openapi.json``
(:func:`epiframe.web.openapi.document`) without plugin endpoints, which depend
on the plugins of each frame. It needs no frame or configuration: the routes of
:data:`epiframe.web.endpoints.ROUTES` are added to a bare Flask app. The release
workflow attaches it to every release::

    uv run python scripts/openapi.py dist/openapi.json
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from flask import Flask

from epiframe.version import VERSION
from epiframe.web.endpoints import ROUTES
from epiframe.web.openapi import document

DEFAULT_OUTPUT = Path("openapi.json")


def core_app() -> Flask:
    """A Flask app with the REST API routes of ePiframe (no plugins)."""
    app = Flask("epiframe")
    for route in ROUTES:
        app.add_url_rule(route.rule, view_func=route.view, methods=list(route.methods))
    return app


def core_document() -> dict[str, Any]:
    return document(core_app(), VERSION)


def parse_arguments(arguments: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"the file to write (default: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args(arguments)


def main(arguments: Sequence[str] | None = None) -> int:
    output: Path = parse_arguments(arguments).output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(core_document(), indent=2) + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
