"""The user's own tasks, by quarter, with a priority and a status.

They are kept for good, in a plain file with a backup for each day, and are not part
of the memory that can be cleared. The model can read them. It can only prepare a
change: app.py shows the change and saves it after a yes.
"""

from __future__ import annotations

import json
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from my_buddy.memory import FOLDER
from my_buddy.outgoing import Outgoing, SendError

STATUSES = ("Not started", "In progress", "Completed")
PRIORITIES = ("P1", "P2", "P3", "Not set")  # In this order, also when sorted.
QUARTERS = ("Q1", "Q2", "Q3", "Q4")
KEEP_BACKUPS = 60
_ORDER = {status: number for number, status in enumerate(("In progress", "Not started", "Completed"))}


def today() -> str:
    now = date.today()
    return f"{now:%A, %d %B %Y}, which is in Q{(now.month - 1) // 3 + 1} {now.year}"


class Tasks:
    def __init__(self, folder: Path = FOLDER) -> None:
        self.path = folder / "tasks.json"
        self._backups = folder / "task backups"
        self._lock = threading.RLock()

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            return json.loads(self.path.read_text("utf-8"))["tasks"]
        except (OSError, ValueError, KeyError, TypeError):
            # Never replace a file that cannot be read: it is the user's data.
            raise SendError(f"I can't read your task file, so I left it alone: {self.path}. "
                            f"Copies are in {self._backups}.") from None

    def _save(self, tasks: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self._backups.mkdir(exist_ok=True)
            backup = self._backups / f"tasks {date.today():%Y-%m-%d}.json"
            if not backup.exists():  # The state before the first change of the day.
                backup.write_bytes(self.path.read_bytes())
                for old in sorted(self._backups.glob("tasks *.json"))[:-KEEP_BACKUPS]:
                    old.unlink()
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"tasks": tasks}, indent=2, ensure_ascii=False) + "\n", "utf-8")
        temporary.replace(self.path)

    def apply(self, changes: list[dict], seen: dict[int, dict]) -> None:
        """Save changes the user has confirmed. seen is what the tasks looked like then."""
        with self._lock:
            tasks = self.load()
            by_id = {task["id"]: task for task in tasks}
            if any(by_id.get(number) != task for number, task in seen.items()):
                raise SendError("The task changed in the meantime, so I saved nothing. Ask again.")
            now = datetime.now().isoformat(timespec="minutes")
            for change in changes:
                task = by_id.get(change["id"]) if "id" in change else None
                if task is None:
                    number = max((t["id"] for t in tasks), default=0) + 1
                    task = {"id": number, "created": now, "completed": "", "updates": []}
                    tasks.append(task)
                fields = {k: v for k, v in change.items() if k not in ("id", "update")}
                if "status" in fields and fields["status"] != task.get("status"):
                    task["completed"] = now if fields["status"] == "Completed" else ""
                    task["updates"].append({"at": now, "text": f"Status: {fields['status']}"})
                task.update(fields)
                if change.get("update"):
                    task["updates"].append({"at": now, "text": change["update"]})
            self._save(tasks)

    def table(self) -> str:
        """All tasks as Markdown, for the window that the tray menu opens."""
        tasks = self.load()
        if not tasks:
            return ('You have no tasks yet. Tell me, for example: "Add a P1 task for Q1: '
                    'finish the report".')
        text = ""
        for year, quarter in sorted({(t["year"], t["quarter"]) for t in tasks}, reverse=True):
            rows = [t for t in tasks if (t["year"], t["quarter"]) == (year, quarter)]
            rows.sort(key=lambda t: (_ORDER[t["status"]], PRIORITIES.index(t["priority"]), t["id"]))
            done = sum(t["status"] == "Completed" for t in rows)
            text += f"## {quarter} {year}: {done} of {len(rows)} completed\n\n"
            text += "| Task | Priority | Status |\n|---|---|---|\n"
            for t in rows:
                title = t["title"].replace("\\", "\\\\").replace("|", "\\|")
                text += f"| {title} | {t['priority']} | {t['status']} |\n"
            text += "\n"
        return text


store = Tasks()


def _one_of(value: Any, allowed: tuple[str, ...], name: str) -> str:
    for option in allowed:
        if str(value).strip().lower() == option.lower():
            return option
    raise SendError(f"{name} must be one of: {', '.join(allowed)}.")


def look(args: Mapping[str, Any]) -> str:
    """List tasks for the model."""
    tasks = store.load()
    if args.get("quarter"):
        tasks = [t for t in tasks if t["quarter"] == _one_of(args["quarter"], QUARTERS, "quarter")]
    if args.get("year"):
        tasks = [t for t in tasks if t["year"] == int(args["year"])]
    if args.get("status"):
        tasks = [t for t in tasks if t["status"] == _one_of(args["status"], STATUSES, "status")]
    lines = []
    for t in sorted(tasks, key=lambda t: (t["year"], t["quarter"], PRIORITIES.index(t["priority"]), t["id"])):
        line = (f"id {t['id']}: {t['title']} | {t['quarter']} {t['year']} | {t['priority']} | "
                f"{t['status']} | added {t['created'][:10]}")
        if t["completed"]:
            line += f" | completed {t['completed'][:10]}"
        for update in t["updates"][-5:]:
            line += f"\n    {update['at'][:10]}: {update['text']}"
        lines.append(line)
    return f"Today is {today()}.\n" + ("\n".join(lines) or "No tasks match.")


def _check(change: Mapping[str, Any], by_id: dict[int, dict]) -> dict:
    result: dict[str, Any] = {}
    if change.get("id"):
        result["id"] = int(change["id"])
        if result["id"] not in by_id:
            raise SendError(f"There is no task with id {result['id']}. Look the tasks up first.")
    if change.get("title"):
        result["title"] = " ".join(str(change["title"]).split())[:300]
    if change.get("quarter"):
        result["quarter"] = _one_of(change["quarter"], QUARTERS, "quarter")
    if change.get("year"):
        result["year"] = int(change["year"])
        if not 2000 <= result["year"] <= 2100:
            raise SendError("That year does not look right.")
    if change.get("priority"):
        result["priority"] = _one_of(change["priority"], PRIORITIES, "priority")
    if change.get("status"):
        result["status"] = _one_of(change["status"], STATUSES, "status")
    if change.get("update"):
        result["update"] = " ".join(str(change["update"]).split())[:1000]
    if "id" not in result:
        missing = [f for f in ("title", "quarter", "year", "priority") if f not in result]
        if missing:
            raise SendError(f"A new task also needs: {', '.join(missing)}. Ask the user.")
        result.setdefault("status", STATUSES[0])
    elif len(result) == 1:
        raise SendError("Say what should change.")
    return result


def _key(task: Mapping[str, Any]) -> tuple:
    return " ".join(task["title"].lower().split()), task["quarter"], task["year"]


def _describe(change: dict, by_id: dict[int, dict]) -> str:
    if "id" not in change:
        text = (f"New: {change['title']}\n   {change['quarter']} {change['year']}, "
                f"{change['priority']}, {change['status']}")
    else:
        old = by_id[change["id"]]
        text = f"{old['title']}\n   {old['quarter']} {old['year']}, {old['priority']}"
        for field in ("title", "quarter", "year", "priority", "status"):
            if field in change and change[field] != old[field]:
                text += f"\n   {field.capitalize()}: {old[field]} \u2192 {change[field]}"
    if change.get("update"):
        text += f"\n   Update: {change['update']}"
    return text


def prepare(args: Mapping[str, Any], my_name: str, hand_over: Callable) -> str:
    """Prepare changes for the user to confirm. Nothing is saved here."""
    by_id = {task["id"]: task for task in store.load()}
    known = {_key(task) for task in by_id.values()}
    changes, skipped = [], 0
    for change in (_check(c, by_id) for c in args["changes"]):
        if "id" not in change:
            if _key(change) in known:  # Reading the same file twice must not double them.
                skipped += 1
                continue
            known.add(_key(change))
        changes.append(change)
    if not changes:
        raise SendError("These tasks are already saved. To change one, use its id."
                        if skipped else "There is nothing to change.")
    numbers = [c["id"] for c in changes if "id" in c]
    if len(numbers) != len(set(numbers)):
        raise SendError("Put all changes to one task together.")
    seen = {number: by_id[number] for number in numbers}
    only = changes[0] if len(changes) == 1 else {}
    if only.get("id") and only.get("status"):
        question = f"Do you want to mark this task as {only['status'].lower()}?"
    elif all("id" not in c for c in changes):
        question = "Add this task?" if only else f"Add these {len(changes)} tasks?"
    else:
        question = "Change this task?" if only else f"Save these {len(changes)} task changes?"
    notes = [f"{skipped} left out, because you already have them."] if skipped else []
    if args.get("remarks"):
        notes.append(" ".join(str(args["remarks"]).split())[:600])
    hand_over(Outgoing(
        "Tasks", "your tasks", "\n\n".join(_describe(c, by_id) for c in changes),
        lambda: store.apply(changes, seen), question=question, verb="Save",
        note="\n".join(notes),
        if_not_sent="Nothing was changed", doing="Saving...",
        done="Saved to your tasks",
    ))
    return "Prepared, NOT saved. The user is now asked to confirm. Reply only: Please confirm."
