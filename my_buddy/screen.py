"""Windows helpers: screenshot, finding the active text box, and typing into it."""

from __future__ import annotations

import ctypes
import io
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

import comtypes.client
from PIL import Image, ImageGrab

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as UIA  # noqa: E402  (generated above)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
advapi32.OpenProcessToken.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
]
advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]

MAX_IMAGE_SIDE = 2000

_TERMINAL_CLASSES = {"consolewindowclass", "cascadia_hosting_window_class", "mintty", "putty"}
_TERMINAL_APPS = {
    "cmd", "powershell", "pwsh", "windowsterminal", "conhost", "wezterm-gui",
    "alacritty", "putty", "mobaxterm", "securecrt", "tabby",
}
_DESKTOP_CLASSES = {"progman", "workerw", "shell_traywnd"}
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"}


@dataclass
class Target:
    """The window and text box the user was in when they called Buddy."""

    hwnd: int
    title: str
    app: str
    can_type: bool
    reason: str = ""  # Why typing is not possible, for the user.
    chat: bool = False


# --- Finding the text box -------------------------------------------------


def foreground() -> int:
    return user32.GetForegroundWindow() or 0


def _window_text(hwnd: int, function) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    function(hwnd, buffer, 512)
    return buffer.value


def _process(hwnd: int) -> tuple[str, bool]:
    """Return the program name and whether it runs as administrator."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return "", True
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        name = os.path.splitext(os.path.basename(buffer.value))[0]
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):
            return name, True
        try:
            elevated, length = wintypes.DWORD(), wintypes.DWORD()
            advapi32.GetTokenInformation(
                token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(length)
            )
            return name, bool(elevated.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def process_runs(pid: int) -> bool:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # Access denied: it exists.
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))
    kernel32.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


def _running_as_admin() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _pattern(element, pattern_id: int, interface):
    pattern = element.GetCurrentPattern(pattern_id)
    return pattern.QueryInterface(interface) if pattern else None


def _check_focused_element() -> tuple[bool, str]:
    """Ask Windows accessibility whether the focused element accepts text."""
    no_box = "I couldn't find a text box to write in, so here is the text to copy."
    try:
        automation = comtypes.client.CreateObject(
            "{e22ad333-b25f-460c-83d0-0581107395c9}", interface=UIA.IUIAutomation2
        )
        # Do not wait long for an app that is busy or not responding.
        automation.ConnectionTimeout = automation.TransactionTimeout = 1500
        element = automation.GetFocusedElement()
        if not element:
            return False, no_box
        if element.CurrentIsPassword:
            return False, "I don't type into password boxes."
        if (element.CurrentName or "").lower().startswith("terminal"):
            return False, "I don't type into terminals, because a new line could run a command."
        kind = element.CurrentControlType
        value = _pattern(element, UIA.UIA_ValuePatternId, UIA.IUIAutomationValuePattern)
        if value is not None:
            editable = kind in (
                UIA.UIA_EditControlTypeId, UIA.UIA_DocumentControlTypeId,
                UIA.UIA_ComboBoxControlTypeId, UIA.UIA_CustomControlTypeId,
                UIA.UIA_GroupControlTypeId,
            )
            if editable and not value.CurrentIsReadOnly:
                return True, ""
        elif kind == UIA.UIA_EditControlTypeId:
            return True, ""
        # Word and classic Outlook use a document that has no value pattern.
        if (element.CurrentClassName or "").lower() == "_wwg":
            return True, ""
        return False, no_box
    except (comtypes.COMError, OSError):
        return False, no_box


def find_target(chat_apps: list[str]) -> Target:
    hwnd = foreground()
    if not hwnd:
        return Target(0, "", "", False, "There is no text box open, so here is the text to copy.")
    title = _window_text(hwnd, user32.GetWindowTextW)
    window_class = _window_text(hwnd, user32.GetClassNameW).lower()
    app, elevated = _process(hwnd)
    lowered = app.lower()
    names = f"{lowered} {title.lower()}" if lowered in _BROWSERS else lowered
    chat = any(name.lower() in names for name in chat_apps)
    if window_class in _DESKTOP_CLASSES:
        ok, reason = False, "There is no text box open, so here is the text to copy."
    elif window_class in _TERMINAL_CLASSES or lowered in _TERMINAL_APPS:
        ok = False
        reason = "I don't type into terminals, because a new line could run a command."
    elif elevated and not _running_as_admin():
        ok = False
        reason = "Windows doesn't let me type into apps running as administrator."
    else:
        ok, reason = _check_focused_element()
    return Target(hwnd, title, app, ok, reason, chat)


def window_title(hwnd: int) -> str:
    return _window_text(hwnd, user32.GetWindowTextW) if hwnd else ""


def program_name(hwnd: int) -> str:
    return _process(hwnd)[0] if hwnd else ""


def find_windows(program: str) -> list[int]:
    """All visible windows with a title that belong to a program."""
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(hwnd, _):
        if (user32.IsWindowVisible(wintypes.HWND(hwnd)) and window_title(hwnd)
                and program_name(hwnd).lower() == program):
            found.append(hwnd)
        return True

    user32.EnumWindows(check, 0)
    return found


def find_window(program: str) -> int:
    return next(iter(find_windows(program)), 0)


# --- Screenshot -----------------------------------------------------------


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
    ]


def capture(hwnd: int) -> Image.Image:
    """Capture the whole screen that holds the given window. Memory only."""
    monitor = user32.MonitorFromWindow(hwnd or None, 2 if hwnd else 1)
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    user32.GetMonitorInfoW(wintypes.HMONITOR(monitor), ctypes.byref(info))
    r = info.rcMonitor
    return ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)


def to_jpeg(image: Image.Image) -> bytes:
    image = image.convert("RGB")
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


# --- Typing ---------------------------------------------------------------


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MouseInput(ctypes.Structure):  # Only here to give the union its real size.
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("ki", _KeyInput), ("mi", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

_KEY_UP, _UNICODE = 0x0002, 0x0004
_VK_RETURN, _VK_SHIFT = 0x0D, 0x10
_MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, left and right Windows


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> _Input:
    return _Input(1, _InputUnion(ki=_KeyInput(vk, scan, flags, 0, 0)))


def _send(keys: list[_Input]) -> bool:
    array = (_Input * len(keys))(*keys)
    return user32.SendInput(len(keys), array, ctypes.sizeof(_Input)) == len(keys)


def press_key(vk: int) -> None:
    _send([_key(vk), _key(vk, flags=_KEY_UP)])
    time.sleep(0.03)


def _modifier_held() -> bool:
    return any(user32.GetAsyncKeyState(key) & 0x8000 for key in _MODIFIERS)


def activate(hwnd: int) -> bool:
    """Bring the user's window back to the front."""
    if not user32.IsWindow(hwnd):
        return False
    for _ in range(20):
        if foreground() == hwnd:
            time.sleep(0.12)  # Give the app a moment to restore its own text box.
            return foreground() == hwnd
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.03)
    return False


class FocusLost(Exception):
    """The user moved to another window, or the window refused the keys."""


def type_text(text: str, target: Target, stopped: Callable[[], bool]) -> None:
    """Type into the target. Stops at once if the user stops it or switches window."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    for char in text:
        # A held Ctrl would turn Enter into Ctrl+Enter, which sends mail in Outlook.
        while _modifier_held() and not stopped():
            time.sleep(0.02)
        if stopped():
            return
        if foreground() != target.hwnd:
            raise FocusLost
        if char == "\n":
            keys = [_key(_VK_RETURN), _key(_VK_RETURN, flags=_KEY_UP)]
            if target.chat:
                keys = [_key(_VK_SHIFT), *keys, _key(_VK_SHIFT, flags=_KEY_UP)]
        elif ord(char) < 32:
            continue
        else:
            raw = char.encode("utf-16-le")
            units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
            keys = [_key(scan=u, flags=_UNICODE) for u in units]
            keys += [_key(scan=u, flags=_UNICODE | _KEY_UP) for u in units]
        if not _send(keys):
            raise FocusLost
        time.sleep(0.004)
