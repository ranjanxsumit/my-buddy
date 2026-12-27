"""What Buddy has learned from its answers, kept for later questions.

Each note is a line or two that the model writes at the end of an answer, with the full
answer and the files it came from. Finding the right notes happens on this PC, so only
a few short ones are sent. The full answer is sent only if the model asks for it.
Everything is encrypted for the current Windows account.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from my_buddy.memory import FOLDER, protect, unprotect
from my_buddy.outgoing import SendError

KEEP = 3000
MAX_ANSWER = 8000
SHOWN = 5  # Notes sent with a question.
_COMMON = set(
    "a about after again all also am an and any are as at be been but by can could did do does "
    "for from get give had has have he her hey him his how i if in into is it its just know let "
    "like me more my no not now of on one or our out please ready say she should show so some "
    "tell that the their them then there they this to up us was we were what when where which "
    "who why will with would yes you your buddy check".split()
)


def _terms(text: str) -> set[str]:
    """Words and numbers for matching: "Garden plans" fits "garden plan"."""
    found = re.findall(r"[^\W_]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in found if len(w) > 1 and w not in _COMMON}


def _stamp(path: str) -> float | None:
    try:
        return round(os.path.getmtime(path), 1)
    except OSError:
        return None


class Notes:
    def __init__(self, folder: Path = FOLDER) -> None:
        self._path = folder / "notes.bin"
        self._lock = threading.RLock()
        self._notes: list[dict] | None = None

    def _load(self) -> list[dict]:
        with self._lock:
            if self._notes is None:
                self._notes = []
                if self._path.exists():
                    try:
                        self._notes = json.loads(unprotect(self._path.read_bytes()))
                    except (OSError, ValueError):  # Keep it, in case it can be recovered.
                        self._path.replace(self._path.with_suffix(".unreadable"))
            return self._notes

    def add(self, question: str, note: str, answer: str, sources: list[str]) -> None:
        note = " ".join(note.split())[:500]
        if not note:
            return
        with self._lock:
            notes = self._load()
            notes.append({
                "id": max((n["id"] for n in notes), default=0) + 1,
                "at": datetime.now().isoformat(timespec="minutes"),
                "q": " ".join(question.split())[:300], "note": note, "answer": answer[:MAX_ANSWER],
                "sources": [[s, _stamp(s)] for s in dict.fromkeys(sources)][:12],
            })
            del notes[:-KEEP]
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_suffix(".tmp")
            temporary.write_bytes(protect(json.dumps(notes, ensure_ascii=False).encode("utf-8")))
            temporary.replace(self._path)

    def find(self, question: str, limit: int = SHOWN) -> list[dict]:
        """The notes that fit best. Rare words count more than common ones."""
        notes, wanted = self._load(), _terms(question)
        if not notes or not wanted:
            return []
        words = [_terms(f"{n['q']} {n['note']} {' '.join(Path(s).name for s, _ in n['sources'])}")
                 for n in notes]
        spread = Counter(word for found in words for word in found)
        scored = []
        for index, found in enumerate(words):
            score = sum(math.log(1 + len(notes) / spread[w]) for w in wanted & found)
            if score:
                scored.append((score, index))
        scored.sort(reverse=True)  # The newer of two equal notes comes first.
        best = scored[0][0] if scored else 0
        return [notes[index] for score, index in scored[:limit] if score >= best * 0.45]

    def for_prompt(self, question: str) -> str:
        """A few short notes for a new conversation."""
        notes = self._load()
        chosen = {n["id"]: n for n in [*self.find(question), *notes[-2:]]}
        return "\n".join(self._line(chosen[i]) for i in sorted(chosen))

    @staticmethod
    def _line(note: dict) -> str:
        line = f"- note {note['id']}, {note['at'][:10]}, asked: {note['q'][:140]}\n  {note['note']}"
        for source, stamp in note["sources"][:4]:
            if stamp is None:
                line += f"\n  from {source}"
                continue
            now = _stamp(source)
            state = ("not there any more" if now is None else
                     "unchanged since" if now == stamp else "CHANGED since")
            line += f"\n  from {source} ({state})"
        return line

    def recall(self, args: Mapping[str, Any]) -> str:
        """The full saved answer of a note, or notes that fit some words."""
        if args.get("note"):
            note = next((n for n in self._load() if n["id"] == int(args["note"])), None)
            if note is None:
                raise SendError("There is no such note.")
            return f"{self._line(note)}\n\nThe full answer then:\n{note['answer']}"
        found = self.find(str(args.get("search") or ""), 10)
        return "\n".join(map(self._line, found)) or "No notes fit."

    def text(self) -> str:
        """For the window that the tray menu opens."""
        notes = self._load()
        if not notes:
            return "Nothing yet. I write a short note after each answer."
        return "\n".join(f"- **{n['at'][:10]}** {n['note']}" for n in reversed(notes[-200:]))

    def clear(self) -> None:
        with self._lock:
            self._notes = []
            for path in (self._path, self._path.with_suffix(".unreadable")):
                path.unlink(missing_ok=True)


store = Notes()


def recall(args: Mapping[str, Any]) -> str:
    return store.recall(args)
