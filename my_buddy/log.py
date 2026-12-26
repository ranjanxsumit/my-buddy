"""A small log for finding problems.

It records what happened and how long it took, never questions, replies or
anything from the screen.
"""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QTimer

from my_buddy.memory import FOLDER

LOG_PATH = FOLDER / "log.txt"
_FREEZE_SECONDS = 3

log = logging.getLogger("my-buddy")
log.addHandler(logging.NullHandler())
log.propagate = False


def start() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_PATH, maxBytes=500_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    def crashed(kind, error, trace) -> None:
        log.error("Unexpected error", exc_info=(kind, error, trace))

    sys.excepthook = crashed
    threading.excepthook = lambda args: crashed(args.exc_type, args.exc_value, args.exc_traceback)
    log.info("Started")


def watch_for_freezes(parent) -> None:
    """If the window stops responding, write down where every thread is."""
    beat = [time.monotonic()]
    timer = QTimer(parent, interval=500)
    timer.timeout.connect(lambda: beat.__setitem__(0, time.monotonic()))
    timer.start()

    def watch() -> None:
        reported = False
        while True:
            time.sleep(1)
            frozen = time.monotonic() - beat[0] > _FREEZE_SECONDS
            if frozen and not reported:
                log.warning("Not responding. Position of every thread:")
                with LOG_PATH.open("a", encoding="utf-8") as file:
                    faulthandler.dump_traceback(file, all_threads=True)
            elif reported and not frozen:
                log.info("Responding again")
            reported = frozen

    threading.Thread(target=watch, daemon=True, name="freeze-watch").start()
