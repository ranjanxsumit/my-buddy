"""The only things Buddy can do on the PC besides writing and answering.

The model can call these functions and nothing else: it has no command line, no
file editing and no web access. Nothing here deletes or changes anything. Messages
are only prepared here: app.py asks the user before anything is sent.
"""

from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import subprocess
import time
import urllib.parse
import winreg
import zipfile
from collections import deque
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Callable, Mapping
from xml.etree import ElementTree

from cursor_sdk.types import CustomTool

from my_buddy import commands, excel, github, music, notes, outlook, render, screen, tasks, teams
from my_buddy.log import log
from my_buddy.outgoing import Outgoing, SendError, best_match, fit, namesakes

MAX_BYTES = 20_000_000
SEARCH_SECONDS = 10

# Folders full of generated files, where nobody keeps their own documents.
_SKIP = {
    "node_modules", "__pycache__", "appdata", "$recycle.bin", "windows", "program files",
    "program files (x86)", "programdata", "site-packages", "system volume information",
}
# Files that hold passwords or keys. Reading them would send them to the model.
_PRIVATE_FOLDERS = {".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", "user data",
                    "credentials", "protect", "vault"}
_PRIVATE_FILE = re.compile(
    r"^\.env(?!\.example$)(\..*)?$|\.(pem|key|pfx|p12|ppk|kdbx|jks|keystore|ovpn|rdp)$"
    r"|^id_(rsa|dsa|ecdsa|ed25519)|kube-?config|^\.(netrc|git-credentials|npmrc|pypirc)$"
    r"|^auth\.json$|password|passwd|credential|secret|^login data|^cookies|token",
    re.IGNORECASE,
)
# Only documents and media are opened. Anything that could run code is just shown.
_OPENABLE = {
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".ppt", ".txt", ".md", ".log",
    ".json", ".yaml", ".yml", ".xml", ".rtf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
    ".mp3", ".wav", ".m4a", ".flac", ".mp4", ".mkv", ".mov",
}
_MEDIA_KEYS = {
    "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
    "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
}
_NO_WINDOW = subprocess.CREATE_NO_WINDOW


class ActionError(Exception):
    """A problem that is explained to the model, so it can tell the user."""


# --- Helpers ---------------------------------------------------------------


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _score(query: str, name: str) -> float:
    """How well a spoken name fits a real one: "my buddy" fits "my-buddy"."""
    wanted, actual = _squash(query), _squash(name)
    if not wanted or not actual:
        return 0
    if wanted == actual or wanted == _squash(Path(name).stem):
        return 3
    if actual.startswith(wanted):
        return 2.5
    if wanted in actual:
        return 2
    words = [_squash(w) for w in re.split(r"[\W_]+", query) if w]
    if len(words) > 1 and all(w in actual for w in words):
        return 1.8
    ratio = difflib.SequenceMatcher(None, wanted, actual).ratio()
    return ratio if ratio >= 0.75 else 0


def _path(text: str) -> Path:
    text = os.path.expandvars(os.path.expanduser(str(text).strip().strip('"')))
    if text.startswith(("\\\\", "//")):
        raise ActionError("Network addresses are not allowed. Use a drive letter instead.")
    path = Path(text)
    if not path.is_absolute():
        raise ActionError("Give the full path. Use find to look it up first.")
    if not path.exists():
        raise ActionError(f"There is nothing at {path}.")
    return path


def is_private(path: Path) -> bool:
    for candidate in {path, path.resolve()}:  # A link must not hide the real file.
        if any(part.lower() in _PRIVATE_FOLDERS for part in candidate.parts):
            return True
        if _PRIVATE_FILE.search(candidate.name):
            return True
    return False


def _default_folders() -> list[Path]:
    home = Path.home()
    first = [home / n for n in ("Projects", "Documents", "Desktop", "Downloads")]
    cloud = [Path(os.environ[n]) for n in ("OneDrive", "OneDriveCommercial") if n in os.environ]
    found: list[Path] = []
    for folder in (*first, *cloud, home):
        if folder.is_dir() and folder not in found:
            found.append(folder)
    return found


def _walk(folders: list[Path], deadline: float):
    """Yield entries, nearest folders first, until the time is up."""
    queue, seen = deque(folders), set()
    while queue and time.monotonic() < deadline:
        folder = queue.popleft()
        key = str(folder).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            continue  # No permission.
        for entry in entries:
            yield entry
            name = entry.name.lower()
            if name in _SKIP or name.startswith((".git", ".venv", "venv")):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    queue.append(Path(entry.path))
            except OSError:
                continue


def _word_text(path: Path) -> str:
    space = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as archive:
        if archive.getinfo("word/document.xml").file_size > MAX_BYTES:
            raise ActionError("This document is too large to read.")
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    return "\n".join(
        "".join(node.text or "" for node in paragraph.iter(f"{space}t"))
        for paragraph in root.iter(f"{space}p")
    )


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    text = ""
    for number, page in enumerate(PdfReader(path).pages, 1):
        text += f"\n[Page {number}]\n{page.extract_text() or ''}"
        if len(text) > 300_000:
            break
    return text


def _excel_text(path: Path, containing: str = "") -> str:
    try:
        return excel.text(path, containing)
    except excel.ExcelError as error:
        raise ActionError(str(error)) from error


def _text(path: Path) -> str:
    if is_private(path):
        raise ActionError("This file may hold passwords or keys, so I don't read it.")
    if path.stat().st_size > MAX_BYTES:
        raise ActionError("This file is larger than 20 MB, which is too large to read.")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _word_text(path)
    if suffix == ".pdf":
        return _pdf_text(path)
    if suffix in (".xlsx", ".xlsm"):
        return _excel_text(path)
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    if b"\0" in data[:8000]:
        raise ActionError(f"I can't read {suffix or 'this kind of'} files, only text, PDF, Word and "
                          "Excel (.xlsx).")
    return data.decode("utf-8-sig", "replace")


def _describe(entry_path: str) -> str:
    try:
        changed = datetime.fromtimestamp(os.path.getmtime(entry_path)).strftime("%Y-%m-%d")
    except OSError:
        changed = "unknown"
    return f"{entry_path} (changed {changed})"


# --- Finding and reading ----------------------------------------------------


def find(args: Mapping[str, Any]) -> str:
    query, kind = args["name"], args.get("kind") or "any"
    folders = [_path(args["folder"])] if args.get("folder") else _default_folders()
    deadline = time.monotonic() + SEARCH_SECONDS
    found: dict[str, float] = {}
    for entry in _walk(folders, deadline):
        score = _score(query, entry.name)
        if not score:
            continue
        try:
            folder = entry.is_dir()
        except OSError:
            continue
        if kind == "file" and folder or kind in ("folder", "repo") and not folder:
            continue
        if kind == "repo" and not os.path.exists(os.path.join(entry.path, ".git")):
            continue
        found[entry.path] = score
        if len(found) >= 300:
            break
    best = sorted(found, key=lambda p: (-found[p], len(p)))[:20]
    note = "" if time.monotonic() < deadline else "\n(The search ran out of time. Naming a folder helps.)"
    return ("\n".join(_describe(p) for p in best) or f'Nothing found for "{query}".') + note


def list_folder(args: Mapping[str, Any]) -> str:
    folder = _path(args["path"])
    if not folder.is_dir():
        raise ActionError("That is a file, not a folder.")
    entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(), e.name.lower()))
    lines = []
    for entry in entries[:300]:
        size = "" if entry.is_dir() else f"  {entry.stat().st_size:,} bytes"
        lines.append(f"{'[folder] ' if entry.is_dir() else ''}{entry.name}{size}")
    more = f"\n... and {len(entries) - 300} more" if len(entries) > 300 else ""
    return ("\n".join(lines) or "The folder is empty.") + more


def read_file(args: Mapping[str, Any]) -> str:
    path = _path(args["path"])
    if path.is_dir():
        raise ActionError("That is a folder. Use list_folder.")
    containing = str(args.get("containing") or "").strip()
    text, start = _text(path), max(0, int(args.get("start") or 0))
    if containing and path.suffix.lower() in (".xlsx", ".xlsm"):
        text = _excel_text(path, containing)
    part = fit(text[start:])
    if start + len(part) < len(text):
        part += (f"\n[Cut here. The file has {len(text):,} characters. "
                 f"Continue with start={start + len(part)}.]")
    return part or "The file is empty."


def search_text(args: Mapping[str, Any]) -> str:
    folder, wanted = _path(args["folder"]), str(args["text"]).lower()
    deadline = time.monotonic() + SEARCH_SECONDS
    hits: list[str] = []
    for entry in _walk([folder], deadline):
        try:
            if not entry.is_file(follow_symlinks=False) or entry.stat().st_size > 2_000_000:
                continue
            path = Path(entry.path)
            if is_private(path) or path.suffix.lower() in (".pdf", ".docx", ".xlsx", ".xlsm"):
                continue
            lines = _text(path).splitlines()
        except (OSError, ActionError):
            continue
        for number, line in enumerate(lines, 1):
            if wanted in line.lower():
                hits.append(f"{path}:{number}: {line.strip()[:200]}")
                if len(hits) >= 60:
                    return "\n".join(hits) + "\n(Stopped at 60 matches.)"
    note = "" if time.monotonic() < deadline else "\n(Ran out of time before the end.)"
    return ("\n".join(hits) or "No matches.") + note


def show_picture(args: Mapping[str, Any]) -> str:
    path = _path(args["path"])
    if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        raise ActionError("Only pictures can be shown this way.")
    if is_private(path) or path.stat().st_size > MAX_BYTES:
        raise ActionError("I don't show this picture.")
    name = render.add_picture(str(path))
    return f"To show it, put this on its own line: ![{path.stem}]({name}) You cannot see it."


# --- Opening ----------------------------------------------------------------

_apps: list[dict] = []


def _installed_apps() -> list[dict]:
    if not _apps:
        command = (
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            "@(Get-StartApps | Select-Object Name,AppID) | ConvertTo-Json -Compress"
        )
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, timeout=30, creationflags=_NO_WINDOW,
        )
        try:
            _apps.extend(json.loads(result.stdout.decode("utf-8", "replace")))
        except json.JSONDecodeError:
            raise ActionError("Windows did not return its list of apps.") from None
    return _apps


def open_app(args: Mapping[str, Any]) -> str:
    name = args["name"]
    ranked = sorted(
        ((_score(name, app["Name"]), -len(app["Name"]), app["Name"], app["AppID"])
         for app in _installed_apps()
         if not re.search(r"uninstall|remove|reset|repair", app["Name"], re.IGNORECASE)),
        reverse=True,
    )
    if not ranked or not ranked[0][0]:
        raise ActionError(f'I found no installed app called "{name}".')
    _, _, title, app_id = ranked[0]
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
    return f"Opened {title}."


def open_path(args: Mapping[str, Any]) -> str:
    path = _path(args["path"])
    if path.is_dir():
        subprocess.Popen(["explorer.exe", str(path)])
        return f"Opened the folder {path}."
    if path.suffix.lower() in _OPENABLE:
        os.startfile(path)
        return f"Opened {path.name}."
    subprocess.Popen(f'explorer.exe /select,"{path}"')
    return f"I don't open this kind of file directly, so I showed {path.name} in its folder."


def _cursor_program() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"cursor\shell\open\command") as key:
            command = winreg.QueryValueEx(key, "")[0]
    except OSError:
        raise ActionError("Cursor does not seem to be installed.") from None
    match = re.match(r'"([^"]+\.exe)"', command)
    if not match or not os.path.exists(match.group(1)):
        raise ActionError("I couldn't find the Cursor program.")
    return match.group(1)


def _cursor_in_front(folder: str) -> bool:
    hwnd = screen.foreground()
    title = screen.window_title(hwnd).lower()
    return screen.program_name(hwnd).lower() == "cursor" and folder.lower() in title


def open_in_cursor(args: Mapping[str, Any]) -> str:
    folder = _path(args["folder"])
    if not folder.is_dir():
        raise ActionError("Give the folder of the repo, not a file.")
    task = str(args.get("task") or "").strip()
    if args.get("kubeconfig"):
        config = _path(args["kubeconfig"])  # Only its location is passed on.
        task += (
            f"\n\nUse the kubeconfig at {config}. Do not print its contents. First tell me which "
            "cluster and context it points to. Only look (get, describe, logs, events). Ask me "
            "before you change, restart or delete anything."
        )
    link = "cursor://anysphere.cursor-deeplink/prompt?text=" + urllib.parse.quote(task, safe="")
    if len(link) > 10_000:
        raise ActionError("The task is too long to hand over. Make it shorter.")
    subprocess.Popen([_cursor_program(), str(folder)], creationflags=_NO_WINDOW)
    if not task:
        return f"Opened {folder.name} in Cursor."
    # The task goes to the Cursor window in front, so be sure it is the right one.
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if _cursor_in_front(folder.name):
            time.sleep(1.5)
            if _cursor_in_front(folder.name):
                os.startfile(link)
                return (f"Opened {folder.name} in Cursor and filled in the task. It has not "
                        "started: the user must check it and confirm it in Cursor.")
        time.sleep(0.3)
    return (f"Opened {folder.name} in Cursor, but its window did not come to the front, so the "
            f"task was not filled in. Give the user this text to paste:\n{task}")


# --- Music ------------------------------------------------------------------


def play_music(args: Mapping[str, Any]) -> str:
    song = str(args["song"]).strip()
    if not song:
        raise ActionError("Say which song.")
    try:
        return f"Spotify is now playing: {music.play(song, str(args.get('artist') or '').strip())}"
    except music.MusicError as error:
        raise ActionError(str(error)) from error


def media_control(args: Mapping[str, Any]) -> str:
    action = args["action"]
    if action not in _MEDIA_KEYS:
        raise ActionError("Unknown media action.")
    for _ in range(5 if action in ("volume_up", "volume_down") else 1):
        screen.press_key(_MEDIA_KEYS[action])
    return f"Pressed the {action.replace('_', ' ')} key."


# --- Messages ---------------------------------------------------------------


_WAITING = " It is NOT sent. The user is now asked to confirm. Reply only: Please confirm."


def _teams_message(args: Mapping[str, Any], my_name: str, prepare: Callable) -> str:
    person, message = str(args["person"]).strip(), str(args["message"]).strip()
    if not person or not message:
        raise ActionError("Both a person and a message are needed.")
    people = teams.find_people(person, my_name)
    if not people:
        raise ActionError(f'Teams found nobody called "{person}".')
    label = people[0] if person.lower() in teams.ME else best_match(people, person)
    if not label:
        raise ActionError(f'Nobody in Teams fits "{person}". Closest: ' + "; ".join(people[:5]))
    prepare(Outgoing("Teams", label, message, lambda: teams.send(label, message),
                     note=namesakes(people, label)))
    return f"Prepared for {label}." + _WAITING


def _email(args: Mapping[str, Any], my_name: str, prepare: Callable) -> str:
    person = str(args["person"]).strip()
    subject, body = " ".join(str(args["subject"]).split()), str(args["body"]).strip()
    if not person or not subject or not body:
        raise ActionError("A person, a subject and a text are needed.")
    if person.lower() in teams.ME:
        raise ActionError("Ask the user for their own email address.")
    draft = outlook.prepare(person, subject, body)
    prepare(Outgoing("Outlook", draft.person, body,
                     lambda: outlook.send(draft, subject, body), subject=subject,
                     note=namesakes(draft.others, draft.person),
                     if_not_sent="Not sent. The draft is still open in Outlook"))
    return f"Drafted for {draft.person}." + _WAITING


# --- The list given to the model ---------------------------------------------


def _schema(required: list[str], **fields: Any) -> dict:
    properties = {
        name: {"type": "string", "description": value} if isinstance(value, str) else value
        for name, value in fields.items()
    }
    return {"type": "object", "properties": properties, "required": required}


# name: (function, text shown to the user, description, input)
ACTIONS: dict[str, tuple] = {
    "find": (
        find, "Looking for it...",
        "Find files, folders or git repos by name. Spoken names may differ a little.",
        _schema(["name"], name="Name or part of it",
                kind={"type": "string", "enum": ["any", "file", "folder", "repo"]},
                folder="Full path to search in. Leave out to search the user's own folders."),
    ),
    "list_folder": (list_folder, "Looking in the folder...", "List what is in a folder.",
                    _schema(["path"], path="Full path")),
    "read_file": (
        read_file, "Reading...", "Read a text, code, PDF, Word or Excel file.",
        _schema(["path"], path="Full path",
                containing="For Excel: only rows with all these words, such as a person's name",
                start={"type": "integer", "description": "Character to continue from"}),
    ),
    "show_picture": (show_picture, "Getting the picture...",
                     "Show a picture file from this PC inside your reply.",
                     _schema(["path"], path="Full path")),
    "search_text": (search_text, "Searching the files...",
                    "Search for exact text inside the files of a folder.",
                    _schema(["folder", "text"], folder="Full path", text="Text to look for")),
    "open_app": (open_app, "Opening the app...", "Open an installed app.",
                 _schema(["name"], name="App name, for example Spotify")),
    "open_path": (open_path, "Opening it...",
                  "Open a folder in File Explorer, or a document in its usual app.",
                  _schema(["path"], path="Full path")),
    "open_in_cursor": (
        open_in_cursor, "Opening Cursor...",
        "Open a folder or repo in the Cursor code editor. For running, debugging or changing "
        "code, also pass a task: it is filled in for Cursor's own agent, and the user confirms it.",
        _schema(["folder"], folder="Full path of the repo",
                task="Clear, complete instructions for the agent, based on the user's request",
                kubeconfig="Full path of a kubeconfig file, only if the user gave one"),
    ),
    "play_music": (play_music, "Opening Spotify...",
                   "Play a song in Spotify. Correct obvious speech errors in the title.",
                   _schema(["song"], song="Song title only", artist="Artist, if known")),
    "github": (
        github.github, "Checking GitHub...",
        "Read GitHub: who works on a repo, its pull requests, its commits, one pull request in "
        "detail, or its code changes (diff). Cannot change anything.",
        _schema(["repo", "what"], repo="Repo name as the user said it",
                what={"type": "string",
                      "enum": ["people", "pull_requests", "commits", "pull_request", "diff"]},
                person="Name as the user said it, or 'me'. Leave out for everyone.",
                state={"type": "string", "enum": ["open", "closed", "merged", "all"],
                       "description": "For pull_requests. Use all for someone's latest one."},
                number={"type": "integer", "description": "For pull_request and diff"},
                part={"type": "integer", "description": "For diff: which part, from 1"},
                limit={"type": "integer", "description": "How many, at most 50"}),
    ),
    "my_tasks": (
        tasks.look, "Looking at your tasks...",
        "List the user's own saved tasks, with quarter, priority, status and updates.",
        _schema([], quarter={"type": "string", "enum": list(tasks.QUARTERS)},
                year={"type": "integer"},
                status={"type": "string", "enum": list(tasks.STATUSES)}),
    ),
    "recall": (
        notes.recall, "Remembering...",
        "Get the full saved answer behind one of your notes, or search all notes.",
        _schema([], note={"type": "integer", "description": "Number of the note"},
                search="Words to look for, if you have no number"),
    ),
    "media_control": (media_control, "Media key...",
                      "Press a media key: play or pause, skip, or change the volume.",
                      _schema(["action"], action={"type": "string", "enum": list(_MEDIA_KEYS)})),
}
# These get the user's name and a way to hand over a prepared message.
MESSAGES: dict[str, tuple] = {
    "teams_message": (
        _teams_message, "Looking in Teams...",
        "Prepare a Microsoft Teams message to one person. The user confirms before it is sent.",
        _schema(["person", "message"],
                person="Name as the user said it, a full entry from an earlier result, or 'me'",
                message="Exact text to send. Keep the user's meaning and add nothing."),
    ),
    "email": (
        _email, "Writing the email in Outlook...",
        "Draft a new email to one person in Outlook. The user confirms before it is sent.",
        _schema(["person", "subject", "body"],
                person="Name as the user said it, or an email address",
                subject="Short subject",
                body="Full plain text with greeting and sign-off. Invent no facts."),
    ),
}
MESSAGES["github_approve"] = (
    github.prepare_approval, "Preparing the approval...",
    "Prepare the approval of a pull request in the user's name, without a comment. The user "
    "confirms before it happens.",
    _schema(["repo", "number"], repo="Repo name", number={"type": "integer"},
            concerns="Problems the user should know before deciding. Shown only to them."),
)
MESSAGES["change_tasks"] = (
    tasks.prepare, "Preparing the change...",
    "Prepare adding or changing the user's own tasks. The user confirms before it is saved.",
    _schema(["changes"],
            remarks="Short note shown with the question: words you mapped, rows you left out, "
                    "anything you assumed. Leave out if there is nothing to say.",
            changes={
        "type": "array",
        "items": _schema(
            [], id={"type": "integer", "description": "From my_tasks. Leave out for a new task."},
            title="Short title in the user's words",
            quarter={"type": "string", "enum": list(tasks.QUARTERS)}, year={"type": "integer"},
            priority={"type": "string", "enum": list(tasks.PRIORITIES)},
            status={"type": "string", "enum": list(tasks.STATUSES)},
            update="A progress note, if the user gave one"),
    }),
)
MESSAGES["change_excel"] = (
    excel.prepare, "Preparing the Excel change...",
    "Prepare changing cells or adding rows in an Excel file. The user confirms before it is saved.",
    _schema(["path", "changes"], path="Full path of the file",
            remarks="Short note shown with the question, if there is something to say",
            changes={
        "type": "array",
        "items": _schema(
            ["sheet", "values"], sheet="Sheet name",
            row={"type": "integer", "description": "Row number from read_file. Leave out to add a row."},
            values={"type": "object", "additionalProperties": {"type": "string"},
                    "description": "New text by column heading, only for what changes"}),
    }),
)
MESSAGES["run_command"] = (
    commands.prepare, "Preparing a command...",
    "Prepare one PowerShell command. The user sees it and must approve it before it runs.",
    _schema(["command", "why"], command="Exactly what to run",
            folder="Full path to run it in. Leave out for the user's Projects folder.",
            why="One short plain sentence for the user"),
)


def _hand_over(function: Callable, my_name: str, prepare: Callable, args: Mapping[str, Any]) -> str:
    return function(args, my_name, prepare)


LABELS = {name: item[1] for name, item in (ACTIONS | MESSAGES).items()}
# After these, a short confirmation is enough.
VISIBLE = {"open_app", "open_path", "open_in_cursor", "play_music", "media_control"}


def describe(name: str, args: Mapping[str, Any]) -> str:
    """One step in plain words, for the list the user sees."""
    def of(key: str) -> str:
        return str(args.get(key) or "")

    if name == "github":
        person = f", {of('person')}" if args.get("person") else ""
        return {
            "people": f"Who works on {of('repo')}",
            "pull_requests": f"Pull requests in {of('repo')}{person}",
            "commits": f"Commits in {of('repo')}{person}",
            "pull_request": f"Details of #{of('number')} in {of('repo')}",
            "diff": f"Reading the code of #{of('number')}, part {of('part') or 1}",
        }.get(of("what"), "GitHub")
    file = Path(of("path") or of("folder")).name
    text = {
        "find": f'Looking for "{of("name")}"', "list_folder": f"Looking in {file}",
        "read_file": f"Reading {file}", "search_text": f'Searching {file} for "{of("text")}"',
        "show_picture": f"Getting {file}", "open_app": f"Opening {of('name')}",
        "open_path": f"Opening {file}", "open_in_cursor": f"Opening {file} in Cursor",
        "play_music": f"Playing {of('song')}", "teams_message": f"Looking for {of('person')} in Teams",
        "email": f"Writing an email to {of('person')}", "my_tasks": "Looking at your tasks",
        "recall": "Remembering what I told you",
    }.get(name, LABELS[name].rstrip("."))
    return text if len(text) <= 90 else text[:88] + "..."


def as_tools(
    started: Callable[[str], None], stopped: Callable[[], bool],
    prepare: Callable[[Outgoing], None] = lambda message: None, my_name: str = "",
    step: Callable[[int, str, str], None] = lambda number, text, state: None,
    terminal: bool = False,
    used: Callable[[str], None] = lambda source: None,
) -> list[CustomTool]:
    numbers = itertools.count(1)

    def wrap(name: str, function: Callable) -> Callable:
        def run(args: Mapping[str, Any], context: Any = None) -> str:
            if stopped():
                return "The user cancelled this."
            started(name)
            number, text, state = next(numbers), describe(name, args), "failed"
            step(number, text, "running")
            try:
                result = fit(function(args), 39_000)
                log.info("Action %s: done", name)
                state = "done"
                if name == "read_file":
                    used(str(_path(args["path"])))
                elif name == "github" and args.get("number"):
                    used(f"GitHub {args.get('repo')} #{int(args['number'])}")
                return result
            except (ActionError, SendError, github.GitHubError) as error:
                log.info("Action %s: refused or not possible", name)
                return f"Not done: {error}"
            except Exception as error:
                log.error("Action %s failed: %s", name, type(error).__name__)
                return f"Not done: {error}"
            finally:
                step(number, text, state)
        return run

    return [
        CustomTool(name=name, description=description, input_schema=schema,
                   execute=wrap(name, function))
        for name, (function, _, description, schema) in ACTIONS.items()
    ] + [
        CustomTool(name=name, description=description, input_schema=schema,
                   execute=wrap(name, partial(_hand_over, function, my_name, prepare)))
        for name, (function, _, description, schema) in MESSAGES.items()
        if terminal or name != "run_command"
    ]
