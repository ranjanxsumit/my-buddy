"""The bar that opens with the shortcut, and the small pill shown while typing."""

from __future__ import annotations

import math
from collections import deque
from typing import Callable

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextBrowser, QToolButton, QVBoxLayout, QWidget,
)

from my_buddy import buddy

WIDTH, COLLAPSED, RADIUS, MAX_BODY = 764, 70, 20, 420

_STYLE = """
* { font-family: 'Segoe UI Variable Text', 'Segoe UI'; color: #ECE8E4; }
QLineEdit { background: transparent; border: none; font-size: 19px;
            selection-background-color: #1B6F94; }
QTextBrowser { background: transparent; border: none; font-size: 15px;
               selection-background-color: #1B6F94; }
QLabel { color: #A8A19B; font-size: 13px; }
QPushButton { background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.12);
              border-radius: 9px; padding: 6px 14px; font-size: 13px; }
QPushButton:hover { background: rgba(255,255,255,0.18); }
QPushButton:focus { border-color: #4FD8FF; }
QPushButton#primary { background: #1B84AD; border-color: #1B84AD; }
QPushButton#primary:hover { background: #239BCA; }
QToolButton { background: transparent; border: none; border-radius: 17px; }
QToolButton:hover { background: rgba(255,255,255,0.12); }
QToolButton:checked { background: #D64545; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,0.22); border-radius: 4px;
                              min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page
    { background: none; height: 0; }
"""


def _mic_icon() -> QIcon:
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor("#CFC8C2")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(QRectF(17, 6, 14, 24), 7, 7)
    p.setPen(QPen(color, 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(11, 12, 26, 25), 180 * 16, 180 * 16)
    p.drawLine(QPointF(24, 37), QPointF(24, 42))
    p.end()
    return QIcon(pixmap)


def _stop_icon() -> QIcon:
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(14, 14, 20, 20), 4, 4)
    p.end()
    return QIcon(pixmap)


class Wave(QWidget):
    """Moving bars that follow the user's voice."""

    BARS = 17

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(118, 34)
        self._levels = deque([0.0] * self.BARS, maxlen=self.BARS)
        self._tick = 0

    def clear(self) -> None:
        self._levels.extend([0.0] * self.BARS)

    def push(self, level: float) -> None:
        self._tick += 1
        self._levels.append(level)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        step = self.width() / self.BARS
        for index, level in enumerate(self._levels):
            # A small ripple shows that it is listening even while it is quiet.
            ripple = 2 * (math.sin(self._tick * 0.35 + index * 0.7) + 1)
            height = 4 + ripple + level * (self.height() - 9)
            painter.setBrush(QColor(79, 216, 255, 130 + round(125 * min(1, level * 1.5))))
            painter.drawRoundedRect(
                QRectF(index * step + 1.5, (self.height() - height) / 2, step - 3, height), 2, 2
            )


class _Panel(QWidget):
    """A dark, rounded, slightly see-through window without a frame."""

    def __init__(self, extra_flags=Qt.WindowType.Widget) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | extra_flags,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(_STYLE)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(RADIUS, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0, QColor(70, 67, 64, 244))
        fill.setColorAt(1, QColor(41, 37, 34, 248))
        painter.fillPath(path, fill)
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
        painter.drawPath(path)


class _Answer(QTextBrowser):
    """Shows model text. Links and images are off, so a reply cannot load anything."""

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)

    def loadResource(self, kind, url):
        return None


class Bar(_Panel):
    submitted = Signal(str)
    dismissed = Signal()
    mic_pressed = Signal()
    mic_released = Signal()
    sign_in_clicked = Signal()
    paste_key_clicked = Signal()
    send_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("My Buddy")
        self._greeting = ""
        self._text = ""
        self._plain = False
        self._has_footer = False
        self._area = QRect()

        self.face = buddy.BuddyFace(38)
        self.input = QLineEdit()
        self.input.setAccessibleName("Ask My Buddy")
        palette = self.input.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#B0AAA4"))
        self.input.setPalette(palette)
        self.input.returnPressed.connect(self._submit)
        self.mic = QToolButton()
        self._mic_icon, self._stop_icon = _mic_icon(), _stop_icon()
        self.mic.setIcon(self._mic_icon)
        self.mic.setIconSize(QSize(22, 22))
        self.mic.setFixedSize(34, 34)
        self.mic.setCheckable(True)
        self.mic.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mic.setToolTip("Hold to talk, or click to start and stop")
        self.mic.setAccessibleName("Speak")
        self.mic.pressed.connect(self.mic_pressed)
        self.mic.released.connect(self.mic_released)

        top = QHBoxLayout()
        top.setContentsMargins(20, 16, 18, 16)
        top.setSpacing(14)
        top.addWidget(self.face)
        top.addWidget(self.input, 1)
        self.wave = Wave()
        self.wave.hide()
        self.voice_level: Callable[[], float] = lambda: 0.0
        self._wave_timer = QTimer(self, interval=45)
        self._wave_timer.timeout.connect(self._follow_voice)
        top.addWidget(self.wave)
        top.addWidget(self.mic)

        self.answer = _Answer()
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.copy_button = QPushButton("Copy")
        self.copy_button.clicked.connect(self._copy)
        self.sign_in_button = QPushButton("Sign in with browser")
        self.sign_in_button.setObjectName("primary")
        self.sign_in_button.clicked.connect(self.sign_in_clicked)
        self.paste_button = QPushButton("Paste a key")
        self.paste_button.clicked.connect(self.paste_key_clicked)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("primary")
        self.send_button.clicked.connect(self.send_clicked)
        self.cancel_button = QPushButton("Don't send")
        self.cancel_button.clicked.connect(self.dismissed)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(self.note, 1)
        for button in (self.paste_button, self.sign_in_button, self.copy_button,
                       self.cancel_button, self.send_button):
            button.setAutoDefault(False)
            footer.addWidget(button)

        self.body = QWidget()
        inner = QVBoxLayout(self.body)
        inner.setContentsMargins(22, 0, 20, 16)
        inner.setSpacing(10)
        inner.addWidget(self.answer, 1)
        inner.addLayout(footer)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addLayout(top)
        outer.addWidget(self.body, 1)
        self.body.hide()

    # --- opening and closing ---

    def open(self, greeting: str, area: QRect, activate: bool = True) -> None:
        self._greeting, self._area = greeting, area
        self.reset()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
        self.show()
        if activate:
            self.raise_()
            self.activateWindow()
            self.input.setFocus()

    def reset(self) -> None:
        self._text = ""
        self.answer.clear()
        self.body.hide()
        self._show_wave(False)
        self.mic.setEnabled(True)
        self.mic.show()
        self.input.setEchoMode(QLineEdit.EchoMode.Normal)
        self.input.clear()
        self.input.setReadOnly(False)
        self.input.setPlaceholderText(self._greeting)
        self.face.set_mood(buddy.IDLE)
        self._place()

    def _place(self) -> None:
        width = min(WIDTH, self._area.width() - 40)
        height = COLLAPSED
        if self.body.isVisibleTo(self):
            document = self.answer.document()
            document.setTextWidth(width - 60)
            text = 0
            if self._text:
                text = min(MAX_BODY, int(document.size().height()) + 8)
            self.answer.setVisible(bool(self._text))
            height += text + (58 if self._has_footer else 28)
        # Without this, Qt still applies the minimum height of the parts just hidden.
        self.layout().invalidate()
        self.layout().activate()
        self.resize(width, height)
        x = self._area.x() + (self._area.width() - width) // 2
        y = self._area.y() + int(self._area.height() * 0.16)
        self.move(x, y)

    # --- states ---

    def ask_for(self, placeholder: str, secret: bool = False) -> None:
        """Use the input line for something other than a question."""
        self.reset()
        self.input.setPlaceholderText(placeholder)
        self.mic.hide()
        if secret:
            self.input.setEchoMode(QLineEdit.EchoMode.Password)
        self.input.setFocus()

    def show_thinking(self) -> None:
        self.input.setReadOnly(True)
        self.mic.setEnabled(False)
        self.face.set_mood(buddy.THINKING)

    def show_spoken(self, text: str) -> None:
        """Show all of what the user said while the model is thinking."""
        self.show_thinking()
        self.input.setPlaceholderText("Thinking...")
        self._text, self._plain = text, True
        self.answer.setPlainText(text)
        self._footer("")

    def start_answer(self, note: str = "", plain: bool = False) -> None:
        self._text, self._plain = "", plain
        self.answer.clear()
        self._footer(note, copy=True)

    def add_text(self, text: str) -> None:
        self._text += text
        scroll = self.answer.verticalScrollBar()
        position = scroll.value()
        if self._plain:
            self.answer.setPlainText(self._text)
        else:
            self.answer.setMarkdown(self._text)
        self._place()
        scroll.setValue(position)

    def finish_answer(self) -> None:
        self._ready("Ask a follow-up...")
        self.face.set_mood(buddy.DONE)

    def show_message(self, text: str, sign_in: bool = False) -> None:
        self._text, self._plain = text, True
        self.answer.setPlainText(text)
        self._footer("", sign_in=sign_in)
        self._ready(self._greeting)
        self.face.set_mood(buddy.IDLE)

    def _ready(self, placeholder: str) -> None:
        self.input.clear()
        self.input.setReadOnly(False)
        self.input.setPlaceholderText(placeholder)
        self.mic.setEnabled(True)
        if self.isActiveWindow():
            self.input.setFocus()

    def show_confirm(self, text: str) -> None:
        """Show a message exactly as it will be sent, and ask."""
        self._text, self._plain = text, True
        self.answer.setPlainText(text)
        self._footer("", confirm=True)
        self._ready('Say "yes" to send, or "no"')
        self.face.set_mood(buddy.LISTENING)

    def _footer(self, note: str, copy: bool = False, sign_in: bool = False,
                confirm: bool = False) -> None:
        self._has_footer = bool(note or copy or sign_in or confirm)
        self.send_button.setVisible(confirm)
        self.cancel_button.setVisible(confirm)
        self.note.setText(note)
        self.note.setVisible(self._has_footer)
        self.copy_button.setText("Copy")
        self.copy_button.setVisible(copy)
        self.sign_in_button.setVisible(sign_in)
        self.paste_button.setVisible(sign_in)
        self.body.show()
        self._place()

    def set_listening(self, on: bool, hint: str = "") -> None:
        self._show_wave(on)
        self.face.set_mood(buddy.LISTENING if on else buddy.IDLE)
        self.input.setPlaceholderText(hint or self._greeting)

    def _show_wave(self, on: bool) -> None:
        self.mic.setChecked(on)
        self.mic.setIcon(self._stop_icon if on else self._mic_icon)
        self.face.level = 0.0
        if on and not self._wave_timer.isActive():
            self.wave.clear()
            self._wave_timer.start()
        elif not on:
            self._wave_timer.stop()
        self.wave.setVisible(on)

    def _follow_voice(self) -> None:
        level = self.voice_level()
        self.face.level = level
        self.wave.push(level)

    # --- events ---

    def _submit(self) -> None:
        text = self.input.text().strip()
        if text and not self.input.isReadOnly():
            self.submitted.emit(text)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._text)
        self.copy_button.setText("Copied")
        QTimer.singleShot(1500, lambda: self.copy_button.setText("Copy"))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismissed.emit()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.dismissed.emit()


class Pill(_Panel):
    """Shown while typing. It never takes the focus away from the user's app."""

    def __init__(self) -> None:
        super().__init__(
            Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.face = buddy.BuddyFace(28)
        self.label = QLabel()
        self.label.setStyleSheet("color: #ECE8E4; font-size: 14px;")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 20, 8)
        row.setSpacing(10)
        row.addWidget(self.face)
        row.addWidget(self.label)
        self._hide = QTimer(self, singleShot=True)
        self._hide.timeout.connect(self.hide)

    def show_text(self, text: str, mood: str, area: QRect, hide_after: int = 0) -> None:
        self._hide.stop()
        self.label.setText(text)
        self.face.set_mood(mood)
        self.adjustSize()
        x = area.x() + (area.width() - self.width()) // 2
        self.move(x, area.bottom() - self.height() - 28)
        self.show()
        if hide_after:
            self._hide.start(hide_after)
