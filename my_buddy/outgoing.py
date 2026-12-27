"""What Teams and email share: a prepared message, and careful use of an app's window.

A message is only prepared by an action. app.py shows it to the user and calls
send after a clear yes.
"""

from __future__ import annotations

import difflib
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

import comtypes
import comtypes.client

from my_buddy import screen
from my_buddy.screen import UIA


class SendError(Exception):
    """The message was not sent, or it is not certain. The text is for the user."""


@dataclass
class Outgoing:
    app: str  # "Teams", "Outlook" or "GitHub"
    person: str  # The full entry, so that the user can tell people apart.
    text: str
    send: Callable[[], None]  # Raises SendError unless it surely went out.
    subject: str = ""
    note: str = ""
    if_not_sent: str = "Not sent"
    question: str = ""  # These four replace the usual wording.
    verb: str = "Send"
    doing: str = ""
    done: str = ""
    command: tuple[str, str] | None = None  # A command and its folder, to run after a yes.

    def summary(self) -> str:
        """Exactly what will be sent, for the user to check."""
        lines = [self.question or f"Send with {self.app} to {self.person}?"]
        if self.note:
            lines.append(self.note)
        if self.subject:
            lines.append(f"\nSubject: {self.subject}")
        return "\n".join(lines) + f"\n\n{self.text}"


def together(first: Outgoing, second: Outgoing) -> Outgoing | None:
    """The user's task list and an Excel plan can be confirmed with one yes."""
    if {first.app, second.app} != {"Tasks", "Excel"}:
        return None
    # Excel first: it can fail, and then the task list must not say something else.
    excel, tasks = (first, second) if first.app == "Excel" else (second, first)

    def send() -> None:
        excel.send()
        try:
            tasks.send()
        except SendError as error:
            raise SendError(f"Saved in {excel.person}, but not in your task list: {error}") from error

    return Outgoing(
        "Excel", excel.person, f"{excel.text}\n\nIn your own task list:\n{tasks.text}", send,
        question=f"Save this in {excel.person} and in your task list?",
        note="\n".join(n for n in (excel.note, tasks.note) if n), verb="Save",
        if_not_sent="Nothing was changed", doing=excel.doing,
        done=f"Saved in {excel.person} and in your tasks",
    )


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def person_name(label: str) -> str:
    """The name in an entry such as "Doe, Jane (JDOE) STAFF" or "Doe, Jane - jane@example.org"."""
    if "(You)" in label:
        return label.split("(You)")[0].strip() + " (You)"
    return re.split(r" \(| - ", label)[0].strip()


def best_match(labels: list[str], name: str) -> str | None:
    """The entry that fits the spoken name best. The app's own order decides a tie."""
    for label in labels:
        if label.lower() == name.lower():
            return label
    wanted = _words(name)

    def score(label: str) -> float:
        words = _words(person_name(label).replace("(You)", ""))
        if not words or not wanted:
            return 0
        close = [max(difflib.SequenceMatcher(None, w, x).ratio() for x in words) for w in wanted]
        return sum(close) / len(close) - 0.02 * max(0, len(words) - len(wanted))

    ranked = sorted(labels, key=lambda label: -score(label))
    return ranked[0] if ranked and score(ranked[0]) >= 0.7 else None


def namesakes(labels: list[str], chosen: str) -> str:
    name = person_name(chosen)
    others = [label for label in labels if label != chosen and person_name(label) == name]
    return f"Same name, not chosen: {'; '.join(others)}" if others else ""


def fit(text: str, limit: int = 36_000) -> str:
    """The start of a text that surely reaches the model.

    The SDK does not pass on longer results. It saves them to a file instead, which
    the model cannot open. Measured in bytes: 40,000 arrives and 60,000 does not.
    """
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")


def tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u200b", "")).strip()


class AppWindow:
    """Reads and uses the controls of one window, like a screen reader does."""

    app = ""

    def __init__(self) -> None:
        self.uia = comtypes.client.CreateObject(
            "{e22ad333-b25f-460c-83d0-0581107395c9}", interface=UIA.IUIAutomation2
        )
        self.uia.ConnectionTimeout = self.uia.TransactionTimeout = 5000
        self._cache = self.uia.CreateCacheRequest()
        for item in (UIA.UIA_NamePropertyId, UIA.UIA_AutomationIdPropertyId):
            self._cache.AddProperty(item)
        self.hwnd = 0

    def all(self, control_type: int, inside=None) -> list[tuple[str, str, object]]:
        """(name, id, element) of every control of a type, read in one go."""
        condition = self.uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, control_type)
        try:
            root = inside or self.uia.ElementFromHandle(self.hwnd)
            found = root.FindAllBuildCache(UIA.TreeScope_Descendants, condition, self._cache)
            items = [found.GetElement(i) for i in range(found.Length)]
            return [(e.CachedName or "", e.CachedAutomationId or "", e) for e in items]
        except comtypes.COMError:
            return []  # The page is just being redrawn.

    def value(self, element):
        pattern = element.GetCurrentPattern(UIA.UIA_ValuePatternId)
        if not pattern:
            raise SendError(f"{self.app} did not let me use its text box.")
        return pattern.QueryInterface(UIA.IUIAutomationValuePattern)

    def text(self, box) -> str:
        """What is in a box. An empty box reports its own label instead."""
        value = self.value(box).CurrentValue or ""
        return "" if value.strip() == (box.CurrentName or "").strip() else value.strip()

    def press(self, element) -> None:
        pattern = element.GetCurrentPattern(UIA.UIA_InvokePatternId)
        if not pattern:
            raise SendError(f"{self.app} did not let me press its button.")
        pattern.QueryInterface(UIA.IUIAutomationInvokePattern).Invoke()

    def type_into(self, element, is_focused: Callable[[object], bool], text: str,
                  chat: bool = False) -> None:
        for _ in range(6):
            # Windows lets only the app with the latest key press change the window in
            # front. 0xE8 is an unused key code, so pressing it has no other effect.
            screen.press_key(0xE8)
            screen.activate(self.hwnd)
            element.SetFocus()
            time.sleep(0.35)
            if screen.foreground() == self.hwnd and is_focused(self.uia.GetFocusedElement()):
                break
        else:
            raise SendError(f"I couldn't put the cursor in {self.app}.")
        try:
            screen.type_text(text, screen.Target(self.hwnd, "", "", True, chat=chat), lambda: False)
        except screen.FocusLost:
            raise SendError("You switched to another window, so I stopped.") from None


@contextmanager
def session(app: str):
    comtypes.CoInitialize()  # Called from worker threads.
    try:
        yield
    except comtypes.COMError as error:
        raise SendError(f"{app} did not respond as expected.") from error
    finally:
        comtypes.CoUninitialize()
