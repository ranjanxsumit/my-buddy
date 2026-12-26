"""The listening ring at the bottom of the screen."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from my_buddy import buddy

_RING, _WIDTH, _TOP = 104, 720, 34
_PADDING_X, _PADDING_Y = 34, 14  # The caption's own padding and border.

_CAPTION = """
QLabel { font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: %dpx; color: #ECE8E4;
         background: rgba(34, 32, 30, 236); border: 1px solid rgba(255,255,255,0.14);
         border-radius: 15px; padding: 6px 16px; }
"""


class Orb(QWidget):
    dismissed = Signal()
    send_now = Signal()
    typed = Signal(str)

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setWindowTitle("My Buddy")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._area = QRect()
        self._level = 0.0
        self.face = buddy.BuddyFace(_RING)
        self.caption = QLabel()
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        column = QVBoxLayout(self)
        column.setContentsMargins(10, _TOP, 10, 8)
        column.setSpacing(24)
        column.addWidget(self.face, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.caption, 0, Qt.AlignmentFlag.AlignHCenter)

    def open(self, area: QRect) -> None:
        self._area = area
        self.set_level(0.0)
        self.show_state("Listening... or just start typing", buddy.LISTENING)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def show_state(self, text: str, mood: str) -> None:
        if mood != buddy.LISTENING:
            self.set_level(0.0)
        self._fit_caption(text)
        self.face.set_mood(mood)
        self.setAccessibleName(text)
        height = _TOP + _RING + 24 + self.caption.height() + 8
        x = self._area.x() + (self._area.width() - _WIDTH) // 2
        self.setGeometry(x, self._area.bottom() - height - 20, _WIDTH, height)

    def _fit_caption(self, text: str) -> None:
        """Show all of the text, with smaller letters if there is a lot of it."""
        widest = min(_WIDTH, self._area.width()) - 20
        for size in (15, 13, 12):
            self.caption.setStyleSheet(_CAPTION % size)
            self.caption.ensurePolished()
            box = self.caption.fontMetrics().boundingRect(
                QRect(0, 0, widest - _PADDING_X, 10_000),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text,
            )
            if box.height() < self._area.height() * 0.4:
                break
        self.caption.setText(text)
        width = min(widest, box.width() + _PADDING_X + 4)
        height = max(box.height() + _PADDING_Y, self.caption.heightForWidth(width))
        self.caption.setFixedSize(width, height)

    def set_level(self, level: float) -> None:
        self._level = self.face.level = level
        self.update()

    def paintEvent(self, event) -> None:
        if self._level <= 0.02:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2, _TOP + _RING / 2)
        for reach, strength in ((12, 150), (22, 90), (31, 45)):
            color = QColor(79, 216, 255, round(strength * min(1.0, 0.35 + self._level)))
            painter.setPen(QPen(color, 2.5))
            radius = _RING / 2 + reach * self._level
            painter.drawEllipse(center, radius, radius)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismissed.emit()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.send_now.emit()
        elif event.text().strip() and event.text().isprintable():
            self.typed.emit(event.text())

    def mousePressEvent(self, event) -> None:
        self.send_now.emit()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.dismissed.emit()
