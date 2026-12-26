"""Sends a message in the Microsoft Teams desktop app, through its own controls.

find_people only looks someone up. send is called after the user has confirmed.
Before it sends, it checks that the right chat is open and that the text is exact.
"""

from __future__ import annotations

import os
import re
import time

import comtypes

from my_buddy import screen
from my_buddy.outgoing import AppWindow, SendError, person_name, session, tidy
from my_buddy.screen import UIA

_SEARCH_ID = "ms-searchux-input"
_COMPOSE_ID = "new-message-"
_PERSON = "Person "
ME = {"me", "myself", "my self", "my own chat"}


class _Teams(AppWindow):
    app = "Teams"

    def connect(self) -> None:
        self.hwnd = screen.find_window("ms-teams")
        if not self.hwnd:
            try:
                os.startfile("msteams:")
            except OSError:
                raise SendError("Teams does not seem to be installed.") from None
        end = time.monotonic() + 30
        while time.monotonic() < end:
            self.hwnd = self.hwnd or screen.find_window("ms-teams")
            # Teams describes its controls only some time after the first request.
            if self.hwnd and self._search_box():
                return
            time.sleep(0.5)
        raise SendError("Teams is open, but I couldn't find its search box.")

    def _search_box(self):
        boxes = self.all(UIA.UIA_ComboBoxControlTypeId)
        return next((e for _, i, e in boxes if i == _SEARCH_ID), None)

    def search(self, name: str) -> list[str]:
        for _ in range(2):  # Now and then the first try shows no suggestions.
            people = self._search_once(name)
            if people:
                return people
        return []

    def _search_once(self, name: str) -> list[str]:
        box = self._search_box()
        if box is None:
            return []
        self.value(box).SetValue("")
        self.type_into(box, lambda e: e.CurrentAutomationId == _SEARCH_ID, name)
        end, before = time.monotonic() + 6, None
        while time.monotonic() < end:
            time.sleep(0.7)
            # Only people are read, not the messages and files that are also listed.
            labels = [n[len(_PERSON):] for n, _, _ in self.all(UIA.UIA_ListItemControlTypeId)
                      if n.startswith(_PERSON)]
            if labels and labels == before:  # Two equal looks: the list is complete.
                return labels
            before = labels
        return []

    def leave_search(self) -> None:
        try:
            if screen.foreground() == self.hwnd:
                screen.press_key(0x1B)
            box = self._search_box()
            if box:
                self.value(box).SetValue("")
        except (comtypes.COMError, SendError):
            pass

    def open_chat(self) -> tuple[str, str, object]:
        """(chat name, id of its message box, message box)"""
        parts = [p.strip() for p in screen.window_title(self.hwnd).split("|")]
        name = parts[1] if len(parts) >= 3 else ""
        for _, item, element in self.all(UIA.UIA_EditControlTypeId):
            if item.startswith(_COMPOSE_ID):
                return name, item, element
        return name, "", None

    def open_person(self, label: str):
        name = person_name(label)
        already_open = self.open_chat()[0]
        people = self.search(name.replace(" (You)", ""))
        if people.count(label) != 1:
            self.leave_search()
            raise SendError("I couldn't find exactly this person again.")
        if already_open == name and sum(person_name(p) == name for p in people) > 1:
            # Both chats have the same title, so a switch could not be checked.
            self.leave_search()
            raise SendError("Two people share this name and one of their chats is open. "
                            "Open a different chat in Teams, then ask me again.")
        self._choose(label)
        end, last, steady = time.monotonic() + 15, "", 0
        while time.monotonic() < end:
            time.sleep(0.5)
            shown, box_id, box = self.open_chat()
            if shown != name or box is None:
                continue
            # Teams replaces the box while a chat loads, and typed text is lost then.
            steady = steady + 1 if box_id == last else 0
            last = box_id
            if steady >= 3:
                return box
        raise SendError("Teams did not show the right chat.")

    def _choose(self, label: str) -> None:
        """Move down the results until exactly this person is highlighted, then Enter."""
        for _ in range(25):
            if screen.foreground() != self.hwnd:
                raise SendError("You switched to another window, so I stopped.")
            screen.press_key(0x28)  # Down
            time.sleep(0.15)
            if self.uia.GetFocusedElement().CurrentName == _PERSON + label:
                screen.press_key(0x0D)  # Enter
                return
        self.leave_search()
        raise SendError("I couldn't select this person in the search results.")

    def write_and_send(self, box, label: str, message: str) -> None:
        if self.text(box):
            raise SendError("There is already an unsent draft in that chat, so I left it alone.")
        self.type_into(
            box, lambda e: (e.CurrentAutomationId or "").startswith(_COMPOSE_ID), message, chat=True
        )
        exact = False
        for _ in range(6):  # Teams reports new text a moment later.
            time.sleep(0.4)
            name, _, box = self.open_chat()
            exact = (box is not None and name == person_name(label)
                     and tidy(self.text(box)) == tidy(message))
            if exact:
                break
        if not exact:
            raise SendError("The text in Teams is not exactly what you confirmed. "
                            "Please check it there and send it yourself.")
        send = [e for n, _, e in self.all(UIA.UIA_ButtonControlTypeId)
                if re.match(r"Send( \(.*\))?$", n)]
        if len(send) != 1:
            raise SendError("I typed the message but couldn't find the Send button.")
        self.press(send[0])

    def was_sent(self) -> bool:
        end = time.monotonic() + 6
        while time.monotonic() < end:
            time.sleep(0.4)
            _, _, box = self.open_chat()
            try:
                if box is not None and not self.text(box):
                    return True
            except comtypes.COMError:
                continue
        return False


def find_people(name: str, my_name: str = "") -> list[str]:
    """Look someone up. Returns the matching entries; nothing is written."""
    me = name.strip().lower() in ME
    if me and not my_name:
        raise SendError("I don't know your name yet.")
    with session("Teams"):
        teams = _Teams()
        teams.connect()
        labels = teams.search(my_name if me else person_name(name))
        teams.leave_search()
    return [label for label in labels if "(You)" in label] if me else labels


def send(label: str, message: str) -> None:
    """Send a message the user has confirmed. Raises SendError if it was not sent."""
    with session("Teams"):
        teams = _Teams()
        teams.connect()
        teams.write_and_send(teams.open_person(label), label, message)
        if not teams.was_sent():
            raise SendError("I pressed Send, but can't tell whether it went out. Check Teams.")
