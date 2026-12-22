"""The release notes of GitHub (Markdown) as safe HTML for the Tools page.

Only what release notes use: headings, bullet lists, paragraphs, ``**bold**``,
``code`` and links (``http(s)`` only). Everything is escaped first, so nothing
of the text becomes HTML of its own.
"""

import re
from collections.abc import Iterable
from itertools import groupby

from markupsafe import Markup, escape

HEADING = re.compile(r"#{1,6}\s+(.*)")
BULLET = re.compile(r"\s*[-*+]\s+(.*)")
INLINE = (
    (re.compile(r"`([^`]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"<strong>\1</strong>"),
    (
        re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)"),
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
    ),
)


def inline(text: str) -> str:
    html = str(escape(text))
    for pattern, replacement in INLINE:
        html = pattern.sub(replacement, html)
    return html


def _block(line: str) -> tuple[str, str]:
    """The kind of ``line`` (h, li, p or an empty one) and its HTML."""
    for kind, pattern in (("h", HEADING), ("li", BULLET)):
        found = pattern.fullmatch(line)
        if found:
            return kind, inline(found[1])
    return ("p", inline(line.strip())) if line.strip() else ("", "")


def _element(kind: str, html: str) -> str:
    if kind == "h":
        return f'<h3 class="h6 mt-3">{html}</h3>'
    return f"<{kind}>{html}</{kind}>" if kind else ""


def _group(is_list: bool, blocks: Iterable[tuple[str, str]]) -> str:
    """The lines of one bullet list, or the other lines one by one."""
    html = "".join(_element(kind, text) for kind, text in blocks)
    return f"<ul>{html}</ul>" if is_list else html


def notes_html(text: str) -> Markup:
    blocks = map(_block, text.splitlines())
    groups = groupby(blocks, key=lambda block: block[0] == "li")
    html = "".join(_group(is_list, group) for is_list, group in groups)
    return Markup(html)  # noqa: S704 (everything escaped by inline)
