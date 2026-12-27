"""Reads Excel files, and changes cells or adds rows after the user has confirmed.

Reading uses openpyxl. Writing uses the installed Excel, invisibly, because only Excel
keeps everything else in the file: labels, filters, views and formatting. A copy of
the file is kept before each change.
"""

from __future__ import annotations

import gc
import re
import shutil
import subprocess
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

import comtypes
import comtypes.client

from my_buddy import screen
from my_buddy.memory import FOLDER
from my_buddy.outgoing import Outgoing, SendError

KINDS = (".xlsx", ".xlsm")
BACKUPS = FOLDER / "excel backups"
KEEP_BACKUPS = 60
# Headings that Excel or a table tool makes up for columns without a name.
_FILLER = re.compile(r"(feature|column)\s*\d+$", re.IGNORECASE)
_SECONDS = 180  # Excel is ended if it hangs, for example on a hidden question.


class ExcelError(SendError):
    pass


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = value.replace(tzinfo=None)
        return value.strftime("%Y-%m-%d" if value.time() == datetime.min.time() else "%Y-%m-%d %H:%M")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


class Sheet:
    def __init__(self, sheet) -> None:
        self.title, self.hidden = sheet.title, sheet.sheet_state != "visible"
        cells = {place: _cell(cell.value) for place, cell in sheet._cells.items()
                 if cell.value is not None}
        self.own = {place: text for place, text in cells.items() if text}
        # Some sheets have thousands of columns with only a made-up heading, "Feature11".
        first = min((row for row, _ in self.own), default=1)
        self.filler = {c for (r, c), text in self.own.items() if r == first and _FILLER.match(text)}
        self.own = {(r, c): text for (r, c), text in self.own.items() if c not in self.filler}
        cells = dict(self.own)
        for area in sheet.merged_cells.ranges:  # A name merged over rows belongs to each.
            text = cells.get((area.min_row, area.min_col))
            if text:
                for row in range(area.min_row, area.max_row + 1):
                    cells[(row, area.min_col)] = text
        self.rows: dict[int, dict[int, str]] = {}
        for (row, column), text in sorted(cells.items()):
            self.rows.setdefault(row, {})[column] = text

    def line(self, row: int) -> str:
        cells = self.rows[row]
        return f"{row}: " + " | ".join(cells.get(c, "") for c in range(1, max(cells) + 1))


def read(path: Path) -> list[Sheet]:
    from openpyxl import load_workbook

    try:
        book = load_workbook(path, data_only=True)  # Values, not formulas. Macros never run.
    except PermissionError:
        raise ExcelError("Excel has this file locked. Save and close it there, then ask again.") from None
    except Exception as error:
        raise ExcelError(f"This Excel file could not be read ({type(error).__name__}). It may be "
                         "protected with a password or a sensitivity label.") from error
    sheets = [Sheet(sheet) for sheet in book.worksheets]
    book.close()
    return sheets


def text(path: Path, containing: str = "") -> str:
    """All sheets as rows of text. With containing, only the top rows and matching rows."""
    sheets, wanted = read(path), words(containing)
    lines = [(sheet, row, words(sheet.line(row))) for sheet in sheets for row in sheet.rows]
    note = ""
    if wanted:
        hits = {(sheet.title, row) for sheet, row, found in lines if wanted <= found}
        note = f'[Only the top rows and rows with "{containing}"]\n'
        # Plans often use only a first name, or show no full name in some of the sheets.
        some = {(sheet.title, row) for sheet, row, found in lines if wanted & found}
        if len(some) > len(hits):
            hits = some
            note = (f'[Only the top rows and rows with any word of "{containing}". Check that '
                    "each one really means this person.]\n")
    parts = []
    for sheet in sheets:
        shown = [sheet.line(row) for number, row in enumerate(sheet.rows)
                 if not wanted or number < 5 or (sheet.title, row) in hits]
        parts.append(f'[Sheet "{sheet.title}"{", hidden" if sheet.hidden else ""}, '
                     f"{len(sheet.rows)} rows with content]\n" + "\n".join(shown))
    return note + "\n\n".join(parts)


# --- Changing ----------------------------------------------------------------


def _columns(sheet: Sheet, names: list[str]) -> tuple[int, dict[str, int]]:
    """The heading row, and the column number of each named heading."""
    wanted = [" ".join(name.lower().split()) for name in names]
    for row in list(sheet.rows)[:15]:
        headings = [(text.lower(), column) for column, text in sheet.rows[row].items()]
        found = {w: [c for text, c in headings if text == w] for w in wanted}
        if all(len(columns) == 1 for columns in found.values()):
            return row, {name: found[w][0] for name, w in zip(names, wanted)}
    top = next(iter(sheet.rows.values()), {})
    raise ExcelError(f'Sheet "{sheet.title}" does not have each of these columns once: '
                     f"{', '.join(names)}. Its first row is: {', '.join(top.values())}")


def prepare(args: Mapping[str, Any], my_name: str, hand_over: Callable) -> str:
    """Prepare changes for the user to confirm. Nothing is written here."""
    path = Path(str(args["path"]))
    if not path.is_absolute() or str(path).startswith("\\\\") or not path.is_file():
        raise ExcelError("Give the full path of a file on this PC. Use find first.")
    if path.suffix.lower() not in KINDS:
        raise ExcelError("Only .xlsx and .xlsm files can be changed.")
    sheets = {sheet.title.lower(): sheet for sheet in read(path)}
    first_name = my_name.split()[0].lower() if my_name else ""
    edits, shown, notes, added = [], [], [], Counter()
    for change in args["changes"]:
        sheet = sheets.get(str(change["sheet"]).strip().lower())
        if not sheet:
            raise ExcelError("There is no such sheet. The sheets are: "
                             + ", ".join(s.title for s in sheets.values()))
        values = {str(k): " ".join(str(v).split())[:2000] for k, v in change["values"].items()}
        if not values:
            raise ExcelError("Say which columns should change.")
        heading, columns = _columns(sheet, list(values))
        if change.get("row"):
            row = int(change["row"])
            if row <= heading or row not in sheet.rows:
                raise ExcelError(f"Row {row} is not a filled row. Read the file again.")
            old = sheet.rows[row]
            new = {name: v for name, v in values.items() if old.get(columns[name], "") != v}
            if not new:
                continue
            lines = [f"   {name}: {old.get(columns[name]) or '(empty)'} \u2192 {v or '(empty)'}"
                     for name, v in new.items()]
            shown.append(f"{sheet.title}, row {row}: {next(iter(old.values()))}\n" + "\n".join(lines))
            if first_name and first_name not in words(" ".join(old.values())):
                notes.append(f"Row {row} does not mention your name.")
            before = {c: t for (r, c), t in sheet.own.items() if r == row}
            edits.append((sheet.title, row, before, {columns[n]: v for n, v in new.items()}, 0,
                          sheet.filler))
        else:
            title_column = min(sheet.rows[heading])
            title = next((v for n, v in values.items() if columns[n] == title_column), "")
            if not title:
                raise ExcelError(f'A new row needs "{sheet.rows[heading][title_column]}".')
            same = [r for r, cells in sheet.rows.items()
                    if cells.get(title_column, "").lower() == title.lower()]
            if same:
                raise ExcelError(f'"{title}" is already in row {same[0]}. Change that row instead.')
            added[sheet.title] += 1
            last = max(sheet.rows)
            lines = [f"   {name}: {v}" for name, v in values.items() if v != title]
            shown.append(f"{sheet.title}, new row: {title}\n" + "\n".join(lines))
            edits.append((sheet.title, last + added[sheet.title], {},
                          {columns[n]: v for n, v in values.items() if v}, last, sheet.filler))
    if not edits:
        raise ExcelError("The file already says this, so there is nothing to change.")
    if args.get("remarks"):
        notes.append(" ".join(str(args["remarks"]).split())[:600])
    hand_over(Outgoing(
        "Excel", path.name, "\n\n".join(shown), lambda: write(path, edits),
        question=f"Save {'this change' if len(edits) == 1 else f'these {len(edits)} changes'} "
                 f"in {path.name}?",
        note="\n".join(notes), verb="Save", if_not_sent="Nothing was changed",
        doing=f"Saving in {path.name}...", done=f"Saved in {path.name}",
    ))
    return "Prepared, NOT saved. The user is now asked to confirm. Reply only: Please confirm."


def _backup(path: Path) -> None:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, BACKUPS / f"{path.stem} {datetime.now():%Y-%m-%d %H%M%S}{path.suffix}")
    copies = sorted(BACKUPS.glob("*.xls*"), key=lambda copy: copy.stat().st_mtime)
    for old in copies[:-KEEP_BACKUPS]:
        old.unlink()


def _change(book, path: Path, edits: list[tuple]) -> None:
    # A function of its own, so that no part of the workbook is still held when Excel
    # closes. Otherwise Windows waits a whole minute for it.
    for title, row, before, _, _, filler in edits:
        sheet = book.Worksheets[title]
        for column in set(range(1, max(before, default=20) + 1)) - filler:
            if _cell(sheet.Cells[row, column].Value[()]) != before.get(column, ""):
                raise ExcelError(f"Row {row} changed in the meantime, so nothing was saved. "
                                 "Ask me again.")
    _backup(path)
    for title, row, _, values, like, _ in edits:
        sheet = book.Worksheets[title]
        if like:  # A new row looks like the last one.
            width = max(values)
            source = sheet.Range[sheet.Cells[like, 1], sheet.Cells[like, width]]
            source.AutoFill(sheet.Range[sheet.Cells[like, 1], sheet.Cells[row, width]], 3)
        for column, text_ in values.items():
            # The ' keeps text such as "=1+1" or "- point" from becoming a formula.
            sheet.Cells[row, column].Value[()] = "'" + text_ if text_[:1] in "=+-@" and text_ else text_


def _running() -> set[int]:
    """The process numbers of every Excel that runs now."""
    result = subprocess.run(["tasklist", "/FI", "IMAGENAME eq EXCEL.EXE", "/FO", "CSV", "/NH"],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return {int(n) for n in re.findall(rb'^"EXCEL\.EXE","(\d+)"', result.stdout, re.I | re.M)}


def _end(pid: int) -> None:
    """End the Excel that Buddy itself started, never one the user opened."""
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def write(path: Path, edits: list[tuple]) -> None:
    """Make changes the user has confirmed. Saves all of them, or nothing."""
    comtypes.CoInitialize()  # Called from a worker thread.
    app = book = watchdog = None
    pid, others = screen.wintypes.DWORD(), _running()
    try:
        try:
            app = comtypes.client.CreateObject("Excel.Application", dynamic=True)
        except OSError:
            raise ExcelError("Excel is needed to change this file, and I couldn't start it.") from None
        screen.user32.GetWindowThreadProcessId(
            screen.wintypes.HWND(app.Hwnd), screen.ctypes.byref(pid))
        if not pid.value or pid.value in others:
            app, pid.value = None, 0  # This is the user's own Excel, so leave it alone.
            raise ExcelError("I couldn't start a separate Excel. Close Excel and ask again.")
        watchdog = threading.Timer(_SECONDS, _end, [pid.value])
        watchdog.daemon = True
        watchdog.start()
        app.Visible = app.DisplayAlerts = app.EnableEvents = False
        app.AutomationSecurity = 3  # Macros stay off.
        book = app.Workbooks.Open(str(path), 0, False)
        if book.ReadOnly:
            raise ExcelError(f"{path.name} is open somewhere else or read-only. Save and close it, "
                             "then ask again. Nothing was changed.")
        _change(book, path, edits)
        book.Save()
    except comtypes.COMError as error:
        raise ExcelError(f"Excel could not save the change. Please check {path.name}. A copy from "
                         f"before is in {BACKUPS}.") from error
    finally:
        try:
            if book is not None:
                book.Close(False)
            if app is not None:
                app.Quit()
        except comtypes.COMError:
            pass
        del book, app
        gc.collect()
        if watchdog is not None:
            watchdog.cancel()
        comtypes.CoUninitialize()
        if pid.value:  # A hidden Excel that stays would keep the file locked.
            end = time.monotonic() + 4
            while screen.process_runs(pid.value) and time.monotonic() < end:
                time.sleep(0.1)
            if screen.process_runs(pid.value):
                _end(pid.value)
