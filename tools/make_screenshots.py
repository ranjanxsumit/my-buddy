"""Draws the README pictures: the real Buddy windows over a made-up desktop.

Nothing is captured from the screen, and all names and messages are invented.
    python tools/make_screenshots.py
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from my_buddy import buddy  # noqa: E402
from my_buddy.bar import Bar, Pill  # noqa: E402
from my_buddy.orb import Orb  # noqa: E402
from my_buddy.outgoing import Outgoing  # noqa: E402
from my_buddy.settings import Settings  # noqa: E402

OUT = ROOT / "docs" / "images"
AREA = QRect(0, 0, 1280, 720)
SCALE = 2
GREETING = Settings(name="Alex").greeting_text
ANSWER = """You have **3 tasks in Q1**. One is completed.

| Task | Priority | Status |
|---|---|---|
| Write the user guide | P1 | In progress |
| Plan the garden party | P2 | Not started |
| Tidy the photo album | P3 | Completed |

```mermaid
flowchart LR
  a["Write"] --> b["Review"]
  b --> c["Correct"]
  c --> b
  b --> d["Publish"]
```
"""
REPLY = "Hi Sam,\n\nMonday works for me. I will bring the draft plan.\n\nBest regards,\nAlex"


def desktop(reply: str = "") -> QPixmap:
    """A plain, invented mail window on a plain background."""
    picture = QPixmap(AREA.size() * SCALE)
    picture.setDevicePixelRatio(SCALE)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    sky = QLinearGradient(0, 0, 1280, 720)
    sky.setColorAt(0, QColor("#31435E"))
    sky.setColorAt(1, QColor("#1B2333"))
    painter.fillRect(AREA, sky)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#F7F8FA"))
    painter.drawRoundedRect(QRectF(150, 50, 980, 620), 12, 12)
    painter.setBrush(QColor("#E6E9EF"))
    painter.drawRoundedRect(QRectF(150, 50, 980, 44), 12, 12)
    painter.drawRect(QRectF(150, 76, 980, 18))

    def write(x, y, text, size=15, color="#2A3140", bold=False):
        font = QFont("Segoe UI")
        font.setPixelSize(size)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(x, y, 900, 400), text)

    write(174, 60, "Mail (example)", 14, "#5B6475")
    write(190, 330, "Project catch-up", 20, bold=True)
    write(190, 362, "From: Sam", 14, "#5B6475")
    write(190, 392, "Hi Alex, can we move our catch-up to Monday?")
    painter.setPen(QColor("#C5CBD6"))
    painter.setBrush(QColor("white"))
    painter.drawRoundedRect(QRectF(190, 436, 900, 190), 8, 8)
    write(208, 450, reply or "Write a reply...", 15, "#2A3140" if reply else "#9AA2B1")
    painter.end()
    return picture


def save(name: str, background: QPixmap, *windows) -> None:
    painter = QPainter(background)
    for window in windows:
        QApplication.processEvents()
        QApplication.processEvents()
        painter.drawPixmap(window.pos(), window.grab())
        window.hide()
    painter.end()
    background.save(str(OUT / name))


def main() -> None:
    os.environ.setdefault("QT_SCALE_FACTOR", str(SCALE))
    app = QApplication([])  # noqa: F841  (must stay alive)
    OUT.mkdir(parents=True, exist_ok=True)

    orb = Orb()
    orb.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    orb.open(AREA)
    orb.set_level(0.75)
    save("listening.png", desktop(), orb)

    pill = Pill()
    pill.show_text("Buddy is writing...   Esc to stop", buddy.THINKING, AREA)
    save("writing.png", desktop(REPLY), pill)

    bar = Bar()
    bar.open(GREETING, AREA, activate=False)
    bar.start_answer()
    bar.add_text(
        "This is an email from **Sam** about your project catch-up.\n\n"
        "- Sam asks to move it to **Monday**\n- Your reply is still empty"
    )
    bar.finish_answer()
    save("explaining.png", desktop(), bar)

    bar.open(GREETING, AREA, activate=False)
    message = Outgoing("Teams", "Sam (example)", "I'm running ten minutes late.", lambda: None)
    bar.show_confirm(message.summary())
    save("confirming.png", desktop(), bar)

    bar.open(GREETING, AREA, activate=False)
    bar.start_answer()
    bar.add_text(ANSWER)
    bar.finish_answer("4 steps, 0:32")
    end = time.time() + 60
    while bar._drawing and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.05)
    save("window.png", desktop(), bar)
    print("Saved", ", ".join(sorted(p.name for p in OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
