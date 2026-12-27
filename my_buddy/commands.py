"""Runs one PowerShell command that the user has approved.

prepare only checks the command and hands it over. app.py shows exactly this text
and starts it after a clear yes.
"""

from __future__ import annotations

import codecs
import os
import re
import subprocess
import threading
import unicodedata
from pathlib import Path
from typing import Any, Callable, Mapping

from my_buddy.outgoing import Outgoing, SendError

MAX_LENGTH = 3000
_COLORS = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)|\r(?!\n)")
# Only for a warning. Leaving a command out here does not make it safe.
_RISKY = re.compile(
    r"\b(remove-|rm|del|erase|rd|rmdir|ri|clear-|format|move-|mv|set-|new-|out-file|add-content"
    r"|stop-|kill|taskkill|restart-|shutdown|reg|sc|schtasks|icacls|takeown|invoke-expression|iex"
    r"|invoke-webrequest|iwr|curl|wget|invoke-restmethod|irm|start-process|install|uninstall"
    r"|push|reset|clean|checkout|rebase|merge|commit|apply|delete|scale|drain|patch|rollout|exec"
    r"|drop|truncate|prune|up|down)\b|>",
    re.IGNORECASE,
)


def default_folder() -> Path:
    projects = Path.home() / "Projects"
    return projects if projects.is_dir() else Path.home()


def prepare(args: Mapping[str, Any], my_name: str, hand_over: Callable) -> str:
    command = str(args["command"]).strip()
    if not command:
        raise SendError("There is no command.")
    if len(command) > MAX_LENGTH:
        raise SendError("The command is too long to check by eye. Use a shorter one.")
    # Invisible characters could make the shown text differ from what runs.
    if any(unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp") and c not in "\n\t"
           for c in command):
        raise SendError("The command contains invisible characters, so I won't run it.")
    folder = Path(os.path.expandvars(str(args.get("folder") or default_folder())))
    if not folder.is_absolute() or str(folder).startswith("\\\\") or not folder.is_dir():
        raise SendError(f"There is no folder {folder} on this PC. Give the full path.")
    text = f"{command}\n\nFolder: {folder}"
    if args.get("why"):
        text += f"\nWhy: {' '.join(str(args['why']).split())}"
    note = "Careful: this may change, send or delete something." if _RISKY.search(command) else ""
    hand_over(Outgoing(
        "PowerShell", str(folder), text, lambda: None, note=note, question="Run this command?",
        verb="Run", if_not_sent="Not run", command=(command, str(folder)),
    ))
    return ("Prepared, NOT run. The user is now asked to approve it. If they do, you get the "
            "output in the next message. Reply only: Please confirm.")


class Command:
    def __init__(self, command: str, folder: str) -> None:
        self.command, self.folder = command, folder
        self.stopped = False
        self._process: subprocess.Popen | None = None

    def start(self, on_output: Callable[[str], None], on_done: Callable[[int], None]) -> None:
        """Start it. The callbacks come from another thread."""
        self._process = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + self.command],
            cwd=self.folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self._read, args=(on_output, on_done), daemon=True).start()

    def _read(self, on_output, on_done) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := os.read(self._process.stdout.fileno(), 65536):
            on_output(decoder.decode(chunk))
        on_done(self._process.wait())

    def stop(self) -> None:
        """End it together with everything it has started."""
        self.stopped = True
        if self._process is not None and self._process.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self._process.pid), "/T", "/F"],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def clean(output: str) -> str:
    return _COLORS.sub("", output.replace("\ufeff", "").replace("\r\n", "\n"))


def for_model(output: str) -> str:
    """The start and the end of a long output, where the useful parts usually are."""
    if len(output) <= 24_000:
        return output or "(no output)"
    return f"{output[:6000]}\n[... {len(output) - 24_000:,} characters left out ...]\n{output[-18_000:]}"
