"""Global shortcuts and starting with Windows."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Callable

import comtypes.client
from PySide6.QtCore import QAbstractNativeEventFilter

from my_buddy.settings import APP_NAME, ROOT

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

_WM_HOTKEY = 0x0312
_NO_REPEAT = 0x4000
_MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8}
_KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "insert": 0x2D}
_KEYS.update({f"f{n}": 0x6F + n for n in range(1, 13)})


def parse_shortcut(text: str) -> tuple[int, int]:
    modifiers = key = 0
    for part in (piece.strip().lower() for piece in text.split("+")):
        if part in _MODIFIERS:
            modifiers |= _MODIFIERS[part]
        elif part in _KEYS and not key:
            key = _KEYS[part]
        elif len(part) == 1 and part.isalnum() and part.isascii() and not key:
            key = ord(part.upper())
        else:
            raise ValueError(f'I don\'t understand the shortcut "{text}" in config.json.')
    if not key:
        raise ValueError(f'The shortcut "{text}" in config.json has no main key.')
    return modifiers, key


class Hotkeys(QAbstractNativeEventFilter):
    """System-wide shortcuts. Windows sends them to the thread that registers them."""

    def __init__(self) -> None:
        super().__init__()
        self._actions: dict[int, Callable[[], None]] = {}

    def register(self, number: int, shortcut: str, action: Callable[[], None]) -> bool:
        """Return False if another app already owns the shortcut."""
        modifiers, key = parse_shortcut(shortcut)
        self.unregister(number)
        if not user32.RegisterHotKey(None, number, modifiers | _NO_REPEAT, key):
            return False
        self._actions[number] = action
        return True

    def unregister(self, number: int) -> None:
        if self._actions.pop(number, None):
            user32.UnregisterHotKey(None, number)

    def nativeEventFilter(self, event_type, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == _WM_HOTKEY and msg.wParam in self._actions:
            self._actions[msg.wParam]()
            return True, 0
        return False, 0


def _startup_link() -> Path:
    return (
        Path(os.environ["APPDATA"])
        / "Microsoft/Windows/Start Menu/Programs/Startup" / f"{APP_NAME}.lnk"
    )


def starts_with_windows() -> bool:
    return _startup_link().exists()


def set_start_with_windows(on: bool) -> None:
    link = _startup_link()
    if not on:
        link.unlink(missing_ok=True)
        return
    python = Path(sys.executable).with_name("pythonw.exe")
    shell = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
    shortcut = shell.CreateShortcut(str(link))
    shortcut.TargetPath = str(python)
    shortcut.Arguments = "-m my_buddy"
    shortcut.WorkingDirectory = str(ROOT)
    shortcut.Description = APP_NAME
    shortcut.Save()
