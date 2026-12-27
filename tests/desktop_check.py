"""Real desktop check, with a made-up reply instead of the model.

TAKES OVER THE KEYBOARD for about 30 seconds: it opens its own two test windows,
presses the shortcut and types into them. Do not touch the PC while it runs. It
stops at once if its own window is not in front. Nothing is sent or saved.
    python tests/desktop_check.py
"""

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QPlainTextEdit, QVBoxLayout, QWidget,
)


def test_window(title: str, copy_to: str) -> None:
    app = QApplication([])
    window = QWidget()
    window.setWindowTitle(title)
    window.resize(700, 300)
    box = QPlainTextEdit()
    QVBoxLayout(window).addWidget(box)
    window.show()
    window.activateWindow()
    box.setFocus()
    timer = QTimer()
    timer.timeout.connect(lambda: Path(copy_to).write_text(box.toPlainText(), "utf-8"))
    timer.start(100)
    QTimer.singleShot(60_000, app.quit)
    app.exec()


def main() -> int:
    from my_buddy import app as app_module
    from my_buddy import screen
    from my_buddy import settings
    from my_buddy.memory import Memory

    folder = Path(tempfile.mkdtemp(prefix="my-buddy-check-"))
    settings.CONFIG_PATH = app_module.CONFIG_PATH = folder / "config.json"
    app_module.Memory = lambda: Memory(folder)
    app_module.notes.store = app_module.notes.Notes(folder)
    app_module.sign_in.load_key = lambda: "not used"

    class FakeAgent:
        kind, reply, delay = "WRITE", [], 0.05

        def __init__(self, _):
            self.stopped = threading.Event()

        def ask(self, key, text, context, image, on_kind, on_text, memory=""):
            self.stopped.clear()
            on_kind(self.kind)
            for piece in self.reply:
                if self.stopped.is_set():
                    return
                on_text(piece)
                time.sleep(self.delay)

        def cancel(self):
            self.stopped.set()

        def warm_up(self): ...
        def end_conversation(self): ...
        def close(self): ...

    app_module.BuddyAgent = FakeAgent
    qt = QApplication([])
    buddy = app_module.Buddy(qt, settings.Settings(
        name="Sam", start_with_windows=False, open_with="text"
    ))
    buddy.start()
    windows, failures = [], 0

    def wait(seconds, condition=lambda: False):
        end = time.time() + seconds
        while time.time() < end:
            qt.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        return condition()

    def press(*keys):
        screen._send([screen._key(k) for k in keys]
                     + [screen._key(k, flags=2) for k in reversed(keys)])

    def check(name, passed, detail=""):
        nonlocal failures
        failures += not passed
        print("PASS" if passed else "FAIL", name, detail, flush=True)

    def new_window(title):
        copy = folder / f"{title}.txt"
        windows.append(subprocess.Popen([sys.executable, __file__, title, str(copy)]))
        find = screen.user32.FindWindowW
        find.restype = screen.wintypes.HWND
        wait(10, lambda: bool(find(None, title)))
        hwnd = find(None, title)
        wait(1)
        screen.user32.SetForegroundWindow(hwnd)
        wait(0.5)
        return hwnd, copy

    def call_buddy():
        wait(0.4)
        press(0x12, 0x20)  # Alt+Space
        return wait(3, buddy.bar.isVisible)

    try:
        owned = app_module.OPEN_KEY in buddy.hotkeys._actions
        check("Alt+Space is free", owned)
        hwnd, copy = new_window("My Buddy check A")
        if screen.foreground() != hwnd or not owned:
            print("STOP: the test window is not in front, or the shortcut is taken.")
            return 1

        FakeAgent.reply = ["Hi,\n\n", "Monday works \u2013 caf\u00e9 \U0001F600.\n", "Sam"]
        check("shortcut opens the bar", call_buddy())
        check("text box found", buddy.target.can_type, buddy.target.reason)
        buddy.submit("reply")
        wait(8, lambda: "Done" in buddy.pill.label.text())
        wait(0.4)
        check("typed exactly", copy.read_text("utf-8") == "".join(FakeAgent.reply))

        def size():
            return len(copy.read_text("utf-8"))

        # Long enough that it can only end early if something stops it.
        FakeAgent.reply, FakeAgent.delay = ["word "] * 200, 0.02
        before = size()
        call_buddy()
        buddy.submit("long")
        started = wait(4, lambda: buddy.typing is not None)
        wait(0.8)
        press(0x1B)  # Esc
        wait(2, lambda: buddy.typing is None)
        wait(0.3)
        length = size()
        wait(0.8)
        check("Esc stops typing", started and before < length < before + 1000
              and size() == length, f"({length - before} of 1000 characters typed)")

        before = size()
        call_buddy()
        buddy.submit("long")
        started = wait(4, lambda: buddy.typing is not None)
        wait(0.4)
        other, other_copy = new_window("My Buddy check B")
        wait(8, buddy.bar.isVisible)
        check("switching window stops typing", started and buddy.typing is None
              and before < size() < before + 1000, f"({size() - before} of 1000 typed)")
        check("other window stays empty", other_copy.read_text("utf-8") == "")
        check("full text is offered", buddy.bar._text == "word " * 200)
    finally:
        for window in windows:
            window.kill()
        buddy.hotkeys.unregister(app_module.OPEN_KEY)
        buddy.tray.hide()
    print("ALL PASSED" if not failures else f"{failures} FAILED", flush=True)
    return failures


if __name__ == "__main__":
    if len(sys.argv) == 3:
        test_window(sys.argv[1], sys.argv[2])
    else:
        code = main()
        sys.stdout.flush()
        os._exit(code)
