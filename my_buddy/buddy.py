"""Draws the buddy: a glowing blue ring, like a sci-fi assistant's display."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

IDLE, LISTENING, THINKING, DONE = "idle", "listening", "thinking", "done"

_CENTER = QPointF(50, 50)
_BLUE, _GREEN = QColor("#4FD8FF"), QColor("#5CF2B8")
# Degrees per tick for the outer and inner rings.
_SPEED = {IDLE: (0.8, -1.2), LISTENING: (2, -3), THINKING: (9, -13), DONE: (0.8, -1.2)}


def _tone(color: QColor, alpha: int) -> QColor:
    tone = QColor(color)
    tone.setAlpha(max(0, min(255, alpha)))
    return tone


def _arcs(painter: QPainter, radius: float, start: float, spans, pen: QPen) -> None:
    painter.setPen(pen)
    box = QRectF(50 - radius, 50 - radius, radius * 2, radius * 2)
    for offset, length in spans:
        painter.drawArc(box, round((start + offset) * 16), round(length * 16))


def paint_buddy(
    painter: QPainter, rect: QRectF, mood: str = IDLE,
    outer: float = 0, inner: float = 0, tick: int = 0, level: float = 0,
) -> None:
    side = min(rect.width(), rect.height())
    small = side < 28  # Fine detail turns to mush at tray size.
    color = _GREEN if mood == DONE else _BLUE
    pulse = (math.sin(tick * 0.12) + 1) / 2
    if mood == LISTENING:  # Follow the voice, with a slow beat while it is quiet.
        pulse = max(level, 0.3 * (math.sin(tick * 0.25) + 1) / 2)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.center().x() - side / 2, rect.center().y() - side / 2)
    painter.scale(side / 100, side / 100)

    # A dark disc keeps the ring readable on a light taskbar.
    painter.setPen(Qt.PenStyle.NoPen)
    disc = QRadialGradient(_CENTER, 50)
    disc.setColorAt(0, QColor(16, 52, 72))
    disc.setColorAt(1, QColor(6, 17, 27))
    painter.setBrush(disc)
    painter.drawEllipse(_CENTER, 49, 49)
    halo = QRadialGradient(_CENTER, 48)
    halo.setColorAt(0, _tone(color, round(110 + 80 * pulse)))
    halo.setColorAt(0.6, _tone(color, 40))
    halo.setColorAt(1, _tone(color, 0))
    painter.setBrush(halo)
    painter.drawEllipse(_CENTER, 48, 48)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    flat = Qt.PenCapStyle.FlatCap
    if small:
        painter.setPen(QPen(color, 9))
        painter.drawEllipse(_CENTER, 38, 38)
    else:
        painter.setPen(QPen(_tone(color, 90), 1.5))
        painter.drawEllipse(_CENTER, 45, 45)
        _arcs(painter, 40, outer, ((0, 100), (125, 55), (205, 125)),
              QPen(color, 5, Qt.PenStyle.SolidLine, flat))
        _arcs(painter, 31, inner, [(n * 30, 17) for n in range(12)],
              QPen(_tone(color, 170), 4, Qt.PenStyle.SolidLine, flat))
        painter.setPen(QPen(_tone(color, 210), 2))
        painter.drawEllipse(_CENTER, 23, 23)

    # The bright core grows with the voice.
    size = (17 if small else 13) + (15 * pulse if mood == LISTENING else 1.5 * pulse)
    core = QRadialGradient(_CENTER, size)
    core.setColorAt(0, QColor(255, 255, 255))
    core.setColorAt(0.5, color.lighter(135))
    core.setColorAt(1, _tone(color, 70))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(core)
    painter.drawEllipse(_CENTER, size, size)
    painter.restore()


def buddy_pixmap(size: int, mood: str = IDLE) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_buddy(painter, QRectF(0, 0, size, size), mood, outer=20, tick=8)
    painter.end()
    return pixmap


def buddy_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 256):
        icon.addPixmap(buddy_pixmap(size))
    return icon


class BuddyFace(QWidget):
    def __init__(self, size: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._mood = IDLE
        self._tick = 0
        self._outer = self._inner = 0.0
        self.level = 0.0
        self.startTimer(40)

    def set_mood(self, mood: str) -> None:
        self._mood = mood
        self.update()

    def timerEvent(self, event) -> None:
        if self.isVisible():
            outer, inner = _SPEED[self._mood]
            self._tick += 1
            boost = 1 + 5 * self.level if self._mood == LISTENING else 1
            self._outer = (self._outer + outer * boost) % 360
            self._inner = (self._inner + inner * boost) % 360
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_buddy(
            painter, QRectF(self.rect()), self._mood,
            self._outer, self._inner, self._tick, self.level,
        )
