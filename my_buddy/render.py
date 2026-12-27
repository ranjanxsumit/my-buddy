"""Turns a reply into rich text: tables, coloured code, diagrams and pictures.

HTML in a reply is shown as text, and nothing is loaded from the internet. Pictures
appear only if the show_picture action has registered them.
"""

from __future__ import annotations

import hashlib
import html
import re

from markdown_it import MarkdownIt
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.util import ClassNotFound
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader

from my_buddy import diagram

STYLE = """
a { color: #6FD6FF; text-decoration: none; }
h1 { font-size: 21px; } h2 { font-size: 18px; } h3, h4 { font-size: 16px; }
code { font-family: 'Cascadia Mono', Consolas; background-color: #1E2126; }
"""
_MONO = "font-family:'Cascadia Mono',Consolas; font-size:13px;"
# A reply with one of these needs the large window.
_RICH = re.compile(r"^\s*(```|~~~|\|.+\|\s*$|!\[)", re.MULTILINE)

pictures: dict[str, str] = {}  # "picture:1" -> path
diagrams: dict[str, QImage | None] = {}  # None: it could not be drawn


def is_rich(text: str) -> bool:
    return len(text) > 1500 or bool(_RICH.search(text))


def add_picture(path: str) -> str:
    name = next((n for n, p in pictures.items() if p == path), f"picture:{len(pictures) + 1}")
    pictures[name] = path
    return name


def _diagram_name(code: str) -> str:
    return "diagram:" + hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]


def keep_diagram(code: str, png: bytes | None) -> None:
    diagrams[_diagram_name(code)] = QImage.fromData(png) if png else None


def image(name: str, width: int, ratio: float) -> QImage | None:
    """A picture or diagram, small enough for the given width."""
    if name.startswith("diagram:"):
        found = diagrams.get(name)
        natural = found.width() / diagram.SCALE if found else 0
    elif name in pictures:
        reader = QImageReader(pictures[name])
        reader.setAutoTransform(True)
        size = reader.size()
        if size.width() > 4000:  # Do not unpack a huge photo at full size.
            reader.setScaledSize(size.scaled(QSize(4000, 4000), Qt.AspectRatioMode.KeepAspectRatio))
        found = reader.read()
        natural = found.width()
    else:
        return None
    if found is None or found.isNull():
        return None
    target = round(min(width, natural) * ratio)
    if found.width() > target:
        found = found.scaledToWidth(target, Qt.TransformationMode.SmoothTransformation)
    else:
        found = found.copy()
    found.setDevicePixelRatio(ratio)
    return found


class Page:
    """One reply as HTML. codes holds the text for each Copy link."""

    def __init__(self, markdown: str) -> None:
        self.codes: list[str] = []
        self.missing: list[str] = []  # Diagrams that still have to be drawn.
        self.html = _markdown.render(markdown, {"page": self})

    def code(self, text: str, language: str) -> str:
        try:
            lexer = get_lexer_by_name(language or "text", stripnl=False)
        except ClassNotFound:
            lexer = TextLexer(stripnl=False)
        body = highlight(text.rstrip("\n"), lexer,
                         HtmlFormatter(noclasses=True, nowrap=True, style="monokai"))
        self.codes.append(text)
        return (
            '<table width="100%" cellspacing="0" cellpadding="7" bgcolor="#1E2126"><tr>'
            f'<td><span style="color:#8A929C; font-size:12px">{html.escape(language)}</span></td>'
            f'<td align="right"><a href="copy:{len(self.codes) - 1}">Copy</a></td></tr>'
            f'<tr><td colspan="2"><pre style="{_MONO} white-space:pre-wrap; margin:0">'
            f"{body.rstrip()}</pre></td></tr></table><p></p>"
        )

    def diagram(self, code: str) -> str:
        name = _diagram_name(code)
        if name not in diagrams:
            self.missing.append(code)
            return "<p><i>Drawing the diagram...</i></p>"
        if diagrams[name] is None:
            return "<p><i>This diagram could not be drawn. Here is its text.</i></p>" + self.code(
                code, "mermaid")
        return f'<p><img src="{name}"></p>'


def _fence(self, tokens, index, options, env) -> str:
    token = tokens[index]
    language = (token.info or "").split()[0].lower() if (token.info or "").split() else ""
    page = env["page"]
    return page.diagram(token.content) if language == "mermaid" else page.code(
        token.content, language)


def _image(self, tokens, index, options, env) -> str:
    source, text = str(tokens[index].attrs.get("src", "")), html.escape(tokens[index].content)
    return f'<img src="{source}"><br>{text}' if source in pictures else f"[{text}]"


def _table(self, tokens, index, options, env) -> str:
    return ('<table border="1" cellspacing="0" cellpadding="6" '
            'style="border-collapse:collapse; border-color:#6A645F">')


_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")
_markdown.add_render_rule("fence", _fence)
_markdown.add_render_rule("image", _image)
_markdown.add_render_rule("table_open", _table)
_markdown.add_render_rule("table_close", lambda self, tokens, index, options, env: "</table><p></p>")


def output_html(title: str, text: str) -> str:
    """A running command and its output, as plain text on a dark ground."""
    return (f'<pre style="{_MONO} white-space:pre-wrap"><span style="color:#6FD6FF">'
            f"&gt; {html.escape(title)}</span>\n{html.escape(text)}</pre>")
