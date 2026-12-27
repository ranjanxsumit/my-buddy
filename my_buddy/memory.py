"""What Buddy remembers about the user.

The user's own questions are saved here, and notes about the answers in notes.py.
Screenshots are never saved. The history is encrypted for the current Windows account. The profile
is a plain text file, so the user can read it and correct it.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import threading
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

FOLDER = Path(os.environ["LOCALAPPDATA"]) / "My Buddy"
KEEP = 500
RECENT = 8  # Few, because notes.py knows more about earlier answers.
RELATED = 5
PROFILE_EVERY = 15
MAX_PROFILE = 4000

# Questions about the user themselves get the whole history, not just a part.
_ABOUT_ME = re.compile(
    r"\b(about me|know me|describe me|who am i|remember|(did|have|do|am) i\b"
    r"|i (asked|said|told)|my (past|history|personality|interests?|habits?|style"
    r"|thoughts?|thinking|strengths?|weakness(es)?|questions?))",
    re.IGNORECASE,
)
_COMMON = set(
    "about after also and any are but can could did does for from get give has have "
    "her him his how into its just like make more need not now one our out please "
    "reply say screen she should some tell that the their them then there they this "
    "was what when where which who why will with work would write you your explain "
    "email mail desktop".split()
)


def _words(text: str) -> set[str]:
    found = re.findall(r"[^\W\d_]{3,}", text.lower())
    return {word for word in found if word not in _COMMON}


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]


def _dpapi(function, data: bytes) -> bytes:
    source = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                          ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    no_prompt = 1
    if not function(ctypes.byref(source), None, None, None, None, no_prompt,
                    ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        _kernel32.LocalFree(result.data)


def protect(data: bytes) -> bytes:
    """Encrypt for the current Windows account."""
    return _dpapi(_crypt32.CryptProtectData, data)


def unprotect(data: bytes) -> bytes:
    return _dpapi(_crypt32.CryptUnprotectData, data)


class Memory:
    def __init__(self, folder: Path = FOLDER) -> None:
        self._history_path = folder / "history.bin"
        self.profile_path = folder / "about_me.md"
        self._lock = threading.RLock()
        self._state = {"questions": [], "since_profile": 0}
        self.problem = ""
        if self._history_path.exists():
            try:
                raw = _dpapi(_crypt32.CryptUnprotectData, self._history_path.read_bytes())
                self._state = json.loads(raw)
            except (OSError, ValueError):
                # Keep the unreadable file, in case it can be recovered.
                self._history_path.replace(self._history_path.with_suffix(".unreadable"))
                self.problem = "I couldn't read my saved history, so I started a new one."

    def _save(self) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(self._state, ensure_ascii=False).encode("utf-8")
        temporary = self._history_path.with_suffix(".tmp")
        temporary.write_bytes(_dpapi(_crypt32.CryptProtectData, raw))
        temporary.replace(self._history_path)

    def add(self, question: str, kind: str, app: str) -> None:
        with self._lock:
            self._state["questions"].append({
                "at": datetime.now().isoformat(timespec="minutes"),
                "q": question[:1000], "kind": kind, "app": app,
            })
            self._state["questions"] = self._state["questions"][-KEEP:]
            self._state["since_profile"] += 1
            self._save()

    def _lines(self, count: int) -> list[str]:
        with self._lock:
            return [f"- {e['at'].replace('T', ' ')} ({e['app'] or 'desktop'}): {e['q']}"
                    for e in self._state["questions"][-count:]]

    @property
    def profile(self) -> str:
        try:
            return self.profile_path.read_text(encoding="utf-8-sig").strip()[:MAX_PROFILE]
        except OSError:
            return ""

    def save_profile(self, text: str) -> None:
        with self._lock:
            self.profile_path.parent.mkdir(parents=True, exist_ok=True)
            self.profile_path.write_text(text.strip()[:MAX_PROFILE] + "\n", encoding="utf-8")
            self._state["since_profile"] = 0
            self._save()

    @property
    def profile_due(self) -> bool:
        return self._state["since_profile"] >= PROFILE_EVERY

    def _related(self, question: str) -> list[str]:
        """Older questions that share the most uncommon words with this one."""
        words = _words(question)
        scored = []
        for index, line in enumerate(self._lines(KEEP)[:-RECENT]):
            shared = len(words & _words(line))
            if shared:
                scored.append((shared, index, line))
        best = sorted(scored, reverse=True)[:RELATED]
        return [line for _, _, line in sorted(best, key=lambda item: item[1])]

    def for_prompt(self, question: str = "") -> str:
        """The part of the memory that goes with each new conversation."""
        parts = []
        if self.profile:
            parts.append(f"About the user:\n{self.profile}")
        about_me = bool(_ABOUT_ME.search(question))
        related = [] if about_me else self._related(question)
        if related:
            parts.append("Older questions that may be related:\n" + "\n".join(related))
        recent = self._lines(KEEP if about_me else RECENT)
        if recent:
            parts.append("Their recent questions, oldest first:\n" + "\n".join(recent))
        return "\n\n".join(parts)

    def for_profile(self) -> str:
        return "\n".join(self._lines(100))

    def history_text(self) -> str:
        return "\n".join(reversed(self._lines(KEEP)))

    def clear(self) -> None:
        with self._lock:
            self._state = {"questions": [], "since_profile": 0}
            for path in (self._history_path, self.profile_path,
                         self._history_path.with_suffix(".unreadable")):
                path.unlink(missing_ok=True)
