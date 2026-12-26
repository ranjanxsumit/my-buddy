"""Plays a song in the Spotify desktop app through its own buttons.

It uses the Windows accessibility interface, like a screen reader does: it fills
in the search box, presses the play button of the best match and then reads
"Now playing" to check the result. No Spotify account access is needed.
"""

from __future__ import annotations

import os
import re
import time

import comtypes
import comtypes.client

from my_buddy import screen
from my_buddy.screen import UIA

_SEARCH_BOX = "What do you want to play?"
_NOW_PLAYING = "Now playing: "
# Versions people rarely mean unless they say so.
_VERSIONS = ("remix", "live", "cover", "karaoke", "instrumental", "lofi", "lo-fi", "slowed",
             "reverb", "sped up", "acoustic", "synthwave", "mashup", "reprise", "8d", "tribute")


class MusicError(Exception):
    pass


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def pick(names: list[str], song: str) -> int | None:
    """Choose a button named "Play <title>". Returns its index in names."""
    wanted, best = _squash(song), None
    for index, name in enumerate(names):
        if not name.startswith("Play "):
            continue
        title = name[5:]
        squashed = _squash(title)
        if not wanted or wanted not in squashed:
            continue
        # "Song (From "Film")" and "Song - 2015" are still the song itself.
        plain = _squash(re.split(r"\(|\[| - | feat", title)[0])
        extra = sum(v in title.lower() and v not in song.lower() for v in _VERSIONS)
        rank = (extra, plain != wanted, index)
        if best is None or rank < best:
            best = rank
    return best[2] if best else None


class _Spotify:
    def __init__(self) -> None:
        self._uia = comtypes.client.CreateObject(
            "{e22ad333-b25f-460c-83d0-0581107395c9}", interface=UIA.IUIAutomation2
        )
        self._uia.ConnectionTimeout = self._uia.TransactionTimeout = 5000
        self._names = self._uia.CreateCacheRequest()
        self._names.AddProperty(UIA.UIA_NamePropertyId)
        self._root = None

    def connect(self, seconds: float = 25) -> None:
        try:
            os.startfile("spotify:")
        except OSError:
            raise MusicError("Spotify does not seem to be installed.") from None
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            hwnd = screen.find_window("spotify")
            if hwnd:
                self._root = self._uia.ElementFromHandle(hwnd)
                if self._search_box():
                    return
            time.sleep(0.4)
        raise MusicError("Spotify opened, but I couldn't find its search box.")

    def _search_box(self):
        condition = self._uia.CreatePropertyCondition(UIA.UIA_NamePropertyId, _SEARCH_BOX)
        try:
            return self._root.FindFirst(UIA.TreeScope_Descendants, condition) or None
        except comtypes.COMError:
            return None  # The page is just changing.

    def _named(self, control_type: int) -> list:
        """All elements of a type with their names, read in one go."""
        condition = self._uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, control_type)
        try:
            found = self._root.FindAllBuildCache(
                UIA.TreeScope_Descendants, condition, self._names
            )
            return [(found.GetElement(i).CachedName or "", found.GetElement(i))
                    for i in range(found.Length)]
        except comtypes.COMError:
            return []

    def search(self, text: str) -> None:
        box = self._search_box()
        pattern = box and box.GetCurrentPattern(UIA.UIA_ValuePatternId)
        if not pattern:
            raise MusicError("I couldn't use Spotify's search box.")
        pattern.QueryInterface(UIA.IUIAutomationValuePattern).SetValue(text)

    def press_play(self, song: str, seconds: float = 10) -> str:
        end, last = time.monotonic() + seconds, None
        while time.monotonic() < end:
            time.sleep(0.5)
            buttons = self._named(UIA.UIA_ButtonControlTypeId)
            index = pick([name for name, _ in buttons], song)
            if index is None:
                continue
            name, button = buttons[index]
            if name != last:  # Results may still be coming in, so look twice.
                last = name
                continue
            try:
                pattern = button.GetCurrentPattern(UIA.UIA_InvokePatternId)
                if pattern:
                    pattern.QueryInterface(UIA.IUIAutomationInvokePattern).Invoke()
                    return name[5:]
            except comtypes.COMError:
                last = None  # The list was redrawn. Try again.
        raise MusicError(f'Spotify shows the search, but I found no play button for "{song}".')

    def now_playing(self) -> str:
        for name, _ in self._named(UIA.UIA_GroupControlTypeId):
            if name.startswith(_NOW_PLAYING):
                return name[len(_NOW_PLAYING):]
        return ""


def play(song: str, artist: str = "") -> str:
    """Play a song and return what Spotify then says is playing."""
    comtypes.CoInitialize()  # Actions run on their own threads.
    try:
        spotify = _Spotify()
        spotify.connect()
        spotify.search(f"{song} {artist}".strip())
        title = spotify.press_play(song)
        end = time.monotonic() + 8
        while time.monotonic() < end:
            time.sleep(0.4)
            playing = spotify.now_playing()
            if _squash(title) in _squash(playing):
                return playing
        raise MusicError(f'I pressed play for "{title}", but Spotify does not show it as playing.')
    except comtypes.COMError as error:
        raise MusicError("Spotify did not respond as expected.") from error
    finally:
        comtypes.CoUninitialize()
