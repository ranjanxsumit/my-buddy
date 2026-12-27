"""Draws a Mermaid diagram as a picture, with the Edge browser that Windows includes.

Edge runs invisibly, with a throw-away profile and without network access. Mermaid
is in the assets folder, so nothing is downloaded.
"""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import winreg
from pathlib import Path

from PIL import Image, ImageChops

_MERMAID = Path(__file__).with_name("assets") / "mermaid.min.js"
_BACKGROUND, _FAILED = "#1E2126", "#FF0000"
SCALE = 2  # Drawn at twice the size, so that it stays sharp.

_PAGE = """<!doctype html><meta charset="utf-8">
<body style="margin:20px;background:{background}"><div id="out"></div>
<script src="{mermaid}"></script><script>
mermaid.initialize({{startOnLoad: false, securityLevel: "strict", theme: "dark",
                    suppressErrorRendering: true}});
mermaid.render("diagram", {code})
  .then(r => {{ document.getElementById("out").innerHTML = r.svg; }})
  .catch(() => {{ document.body.style.background = "{failed}"; }});
</script>"""


def _edge() -> str | None:
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, path) as key:
                return winreg.QueryValueEx(key, "")[0]
        except OSError:
            continue
    return None


def draw(code: str) -> bytes | None:
    """Return a PNG, or None if it cannot be drawn. Takes some seconds; use a thread."""
    edge = _edge()
    if not edge:
        return None
    with tempfile.TemporaryDirectory(prefix="my-buddy-diagram-", ignore_cleanup_errors=True) as d:
        folder = Path(d)
        page, picture = folder / "page.html", folder / "out.png"
        page.write_text(_PAGE.format(
            background=_BACKGROUND, failed=_FAILED, mermaid=_MERMAID.as_uri(),
            code=json.dumps(code).replace("<", "\\u003c"),  # It must not end the script.
        ), "utf-8")
        try:
            subprocess.run(
                [edge, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
                 f"--user-data-dir={folder / 'profile'}", "--host-resolver-rules=MAP * ~NOTFOUND",
                 f"--force-device-scale-factor={SCALE}", "--window-size=1400,2800",
                 "--virtual-time-budget=8000", f"--screenshot={picture}", page.as_uri()],
                capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            image = Image.open(picture).convert("RGB")
        except (OSError, subprocess.TimeoutExpired):
            return None
    color = image.getpixel((1, 1))
    box = ImageChops.difference(image, Image.new("RGB", image.size, color)).getbbox()
    if color == (255, 0, 0) or not box:
        return None
    edge_space = 16 * SCALE
    result = Image.new(
        "RGB", (box[2] - box[0] + 2 * edge_space, box[3] - box[1] + 2 * edge_space), color
    )
    result.paste(image.crop(box), (edge_space, edge_space))
    buffer = io.BytesIO()
    result.save(buffer, "PNG")
    return buffer.getvalue()
