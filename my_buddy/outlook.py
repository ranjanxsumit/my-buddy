"""Drafts an email in the new Outlook for Windows, and sends it after a yes.

prepare opens a draft and fills in one recipient. send is called after the user
has confirmed. It checks the recipient, subject and text again before it sends.
"""

from __future__ import annotations

import os
import re
import time
import urllib.parse
from dataclasses import dataclass

import comtypes

from my_buddy import screen
from my_buddy.outgoing import AppWindow, SendError, best_match, namesakes, session, tidy
from my_buddy.screen import UIA

_ADDRESS = re.compile(r"[^@\s<>,;:?&]+@[^@\s<>,;:?&]+\.[A-Za-z]{2,}")
_SUGGESTION = "FloatingSuggestionsItemId"
_MAX_LINK = 1900  # Longer links can be cut off by Windows.


@dataclass
class Draft:
    hwnd: int
    person: str
    address: str
    others: list[str]


def address_in(text: str) -> str:
    found = _ADDRESS.search(text)
    return found.group(0).lower() if found else ""


class _Outlook(AppWindow):
    app = "Outlook"

    def open_draft(self, subject: str, body: str) -> None:
        old = set(screen.find_windows("olk"))
        link = "mailto:?subject=" + urllib.parse.quote(subject, safe="")
        full = f"{link}&body=" + urllib.parse.quote(body.replace("\n", "\r\n"), safe="")
        fits = len(full) <= _MAX_LINK
        try:
            os.startfile(full if fits else link)
        except OSError:
            raise SendError("No email app is set up in Windows.") from None
        end = time.monotonic() + 30
        while time.monotonic() < end:
            time.sleep(0.5)
            for hwnd in screen.find_windows("olk"):
                self.hwnd = hwnd
                if hwnd not in old and self.to_box() and self.body_box():
                    if not fits:
                        self.type_into(self.body_box(),
                                       lambda e: e.CurrentName == "Message body", body)
                    return
        raise SendError("The new Outlook did not open a draft. Is it your default email app?")

    def to_box(self):
        groups = self.all(UIA.UIA_GroupControlTypeId)
        return next((e for n, _, e in groups if n == "To" and e.CurrentIsKeyboardFocusable), None)

    def _edit(self, name: str):
        return next((e for n, _, e in self.all(UIA.UIA_EditControlTypeId) if n == name), None)

    def subject_box(self):
        return self._edit("Subject")

    def body_box(self):
        return self._edit("Message body")

    def suggestions(self) -> list[tuple[str, object]]:
        items = self.all(UIA.UIA_ListItemControlTypeId)
        return [(n, e) for n, i, e in items if i.startswith(_SUGGESTION) and address_in(n)]

    def add_person(self, person: str) -> tuple[str, list[str]]:
        self.type_into(self.to_box(), lambda e: e.CurrentName == "To", address_in(person) or person)
        end, before, labels = time.monotonic() + 8, None, []
        while time.monotonic() < end:
            time.sleep(0.7)
            labels = [label for label, _ in self.suggestions()]
            if labels and labels == before:
                break
            before = labels
        wanted = address_in(person)
        if wanted:
            label = next((n for n in labels if address_in(n) == wanted), None)
        else:
            label = best_match(labels, person)
        if not label:
            raise SendError(f'Outlook found nobody called "{person}". The draft is still open.')
        if not wanted and namesakes(labels, label):
            # Start again with the exact address, so the right one of them is certain.
            for _ in person:
                screen.press_key(0x08)  # Backspace
            self.add_person(address_in(label))
            return label, labels
        self.press(next(e for n, e in self.suggestions() if n == label))
        for _ in range(10):
            time.sleep(0.4)
            if self.recipients():
                return label, labels
        raise SendError("Outlook did not accept the recipient. The draft is still open.")

    def recipients(self) -> list[str]:
        """What the To box holds now."""
        box = self.to_box()
        if box is None:
            return []
        return [n for n, _, _ in self.all(UIA.UIA_TextControlTypeId, inside=box) if tidy(n)]


def prepare(person: str, subject: str, body: str) -> Draft:
    """Open a draft and fill it in. Nothing is sent."""
    with session("Outlook"):
        outlook = _Outlook()
        outlook.open_draft(subject, body)
        label, labels = outlook.add_person(person)
        return Draft(outlook.hwnd, label, address_in(label), labels)


def send(draft: Draft, subject: str, body: str) -> None:
    """Send a draft the user has confirmed. Raises SendError if it was not sent."""
    with session("Outlook"):
        outlook = _Outlook()
        outlook.hwnd = draft.hwnd
        if draft.hwnd not in screen.find_windows("olk"):
            raise SendError("The draft window was closed, so nothing was sent.")
        people, box, text = outlook.recipients(), outlook.subject_box(), outlook.body_box()
        name = draft.person.split(" - ")[0].strip().lower()
        right = len(people) == 1 and (draft.address in people[0].lower() or name in people[0].lower())
        if not right:
            raise SendError("The recipient in Outlook changed, so I didn't send it.")
        if box is None or tidy(outlook.text(box)) != tidy(subject):
            raise SendError("The subject in Outlook changed, so I didn't send it.")
        # Outlook may add the user's own signature below the text.
        if text is None or not tidy(outlook.text(text)).startswith(tidy(body)):
            raise SendError("The text in Outlook changed, so I didn't send it.")
        buttons = [e for n, _, e in outlook.all(UIA.UIA_ButtonControlTypeId) if n.strip() == "Send"]
        if len(buttons) != 1:
            raise SendError("I couldn't find Outlook's Send button.")
        outlook.press(buttons[0])
        end = time.monotonic() + 12
        while time.monotonic() < end:  # Outlook closes the draft once it is on its way.
            time.sleep(0.4)
            if draft.hwnd not in screen.find_windows("olk"):
                return
        raise SendError("I pressed Send, but the draft is still open. Please check Outlook.")
