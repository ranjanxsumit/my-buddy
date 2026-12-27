"""Lets cursor-sdk 1.7.0 start on Windows with Python 3.11.

The SDK waits for its helper process with os.get_blocking and a selector. On
Windows, the first needs Python 3.12 and the second does not work on pipes. This
swaps in a plain blocking read that does the same job. It touches a private
function, so requirements.txt pins the SDK version.
"""

from __future__ import annotations

import os
import subprocess
import threading

from cursor_sdk import _bridge
from cursor_sdk.errors import CursorSDKError


def _read_discovery(process, timeout, lines=None):
    if process.stderr is None:
        raise CursorSDKError("Bridge process stderr is unavailable")
    buffered = lines if lines is not None else _bridge.StderrLines()
    seen: list[str] = []
    # Killing the process ends the blocking read below.
    watchdog = threading.Timer(timeout, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        while chunk := os.read(process.stderr.fileno(), 8192):
            buffered.feed(chunk)
            while (line := buffered.pop_line()) is not None:
                seen.append(line)
                discovery = _bridge.parse_discovery_line(line)
                if discovery is not None:
                    return discovery
        raise CursorSDKError("The Cursor helper did not start: " + "".join(seen)[-500:])
    finally:
        watchdog.cancel()


# Where the SDK keeps its copies of screenshots and conversations. Without this they
# would stay in the .cursor folder of the user for good.
data_folder = ""


class _QuietSubprocess:
    """The subprocess module, except that Popen opens no console window."""

    def __getattr__(self, name):
        return getattr(subprocess, name)

    @staticmethod
    def Popen(*args, **kwargs):
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        if data_folder:
            kwargs["env"] = {**(kwargs.get("env") or os.environ), "CURSOR_DATA_DIR": data_folder}
        return subprocess.Popen(*args, **kwargs)


def apply() -> None:
    _bridge._read_discovery = _read_discovery
    _bridge.subprocess = _QuietSubprocess()
