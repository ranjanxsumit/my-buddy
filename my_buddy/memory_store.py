"""In-memory conversation store for the Cursor SDK.

The SDK's default store is a SQLite file, which would put screenshots on disk.
This one keeps everything in RAM and is emptied when the bar closes.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Mapping


def _matches(value: str, wanted: Any) -> bool:
    return not wanted or value in wanted


def _page(items: list, limit: Any, cursor: Any, key) -> dict[str, Any]:
    if cursor:
        ids = [key(item) for item in items]
        items = items[ids.index(cursor) + 1:] if cursor in ids else []
    if limit and len(items) > int(limit):
        items = items[: int(limit)]
        return {"items": items, "nextCursor": key(items[-1])}
    return {"items": items}


class _Agents:
    def __init__(self, lock: threading.RLock) -> None:
        self.lock, self.rows = lock, {}

    def get(self, payload: Mapping[str, Any]):
        with self.lock:
            return self.rows.get(payload["agentId"])

    def create(self, payload: Mapping[str, Any]):
        with self.lock:
            agent = dict(payload["agent"])
            self.rows[agent["agentId"]] = agent
            return agent

    update = create

    def delete(self, payload: Mapping[str, Any]) -> None:
        wanted = payload.get("filter") or {}
        with self.lock:
            for key, row in list(self.rows.items()):
                same_cwd = not wanted.get("cwd") or row.get("cwd") == wanted["cwd"]
                if _matches(key, wanted.get("agentIds")) and same_cwd:
                    del self.rows[key]

    def list(self, payload: Mapping[str, Any]):
        wanted = payload.get("filter") or {}
        with self.lock:
            rows = [r for r in self.rows.values()
                    if not wanted.get("cwd") or r.get("cwd") == wanted["cwd"]]
        rows.sort(key=lambda r: (r.get("updatedAt", 0), r["agentId"]), reverse=True)
        return _page(rows, wanted.get("limit"), wanted.get("cursor"), lambda r: r["agentId"])


class _Runs:
    def __init__(self, lock: threading.RLock) -> None:
        self.lock, self.rows = lock, {}

    def get(self, payload: Mapping[str, Any]):
        with self.lock:
            row = self.rows.get(payload["runId"])
            return row if row and row.get("agentId") == payload.get("agentId") else None

    def create(self, payload: Mapping[str, Any]):
        with self.lock:
            run = dict(payload["run"])
            self.rows[run["runId"]] = run
            return run

    update = create

    def _select(self, wanted: Mapping[str, Any]) -> list[dict]:
        return [r for r in self.rows.values()
                if _matches(r["runId"], wanted.get("runIds"))
                and _matches(r["agentId"], wanted.get("agentIds"))]

    def delete(self, payload: Mapping[str, Any]) -> None:
        with self.lock:
            for row in self._select(payload.get("filter") or {}):
                del self.rows[row["runId"]]

    def list(self, payload: Mapping[str, Any]):
        wanted = payload.get("filter") or {}
        with self.lock:
            rows = self._select(wanted)
        rows.sort(key=lambda r: (r.get("turnNumber", 0), r["runId"]))
        return _page(rows, wanted.get("limit"), wanted.get("cursor"), lambda r: r["runId"])


class _RunEvents:
    def __init__(self, lock: threading.RLock) -> None:
        self.lock, self.rows = lock, {}

    def append(self, payload: Mapping[str, Any]):
        with self.lock:
            events = self.rows.setdefault(payload["runId"], [])
            key = payload.get("idempotencyKey")
            if key:
                for event in events:
                    if event["idempotencyKey"] == key:
                        return event
            seq = len(events) + 1
            event = {
                "runId": payload["runId"],
                "seq": seq,
                "offset": str(seq),
                "eventType": payload["eventType"],
                "payload": payload.get("payload"),
                "payloadRef": payload.get("payloadRef"),
                "idempotencyKey": key,
                "createdAt": int(time.time() * 1000),
            }
            events.append(event)
            return event

    def list(self, payload: Mapping[str, Any]):
        after = int(payload.get("afterOffset") or 0)
        with self.lock:
            items = [e for e in self.rows.get(payload["runId"], []) if e["seq"] > after]
        if payload.get("limit"):
            items = items[: int(payload["limit"])]
        result: dict[str, Any] = {"items": items}
        if items:
            result["nextOffset"] = items[-1]["offset"]
        return result

    def delete(self, payload: Mapping[str, Any]) -> None:
        wanted = (payload.get("filter") or {}).get("runIds")
        with self.lock:
            for key in list(self.rows):
                if _matches(key, wanted):
                    del self.rows[key]


class _Checkpoints:
    def __init__(self, lock: threading.RLock) -> None:
        self.lock, self.rows = lock, {}

    def get(self, payload: Mapping[str, Any]):
        with self.lock:
            data = self.rows.get((payload["agentId"], payload["blobId"]))
        return {"found": False} if data is None else {"found": True, "data": data}

    def create(self, payload: Mapping[str, Any]) -> None:
        with self.lock:
            self.rows[(payload["agentId"], payload["blobId"])] = payload.get("data", "")

    update = create

    def _select(self, wanted: Mapping[str, Any]) -> list[tuple[str, str]]:
        return [key for key in self.rows
                if _matches(key[0], wanted.get("agentIds"))
                and _matches(key[1], wanted.get("blobIds"))]

    def delete(self, payload: Mapping[str, Any]) -> None:
        with self.lock:
            for key in self._select(payload.get("filter") or {}):
                del self.rows[key]

    def list(self, payload: Mapping[str, Any]):
        wanted = payload.get("filter") or {}
        with self.lock:
            blobs = sorted({key[1] for key in self._select(wanted)})
        return _page(blobs, wanted.get("limit"), wanted.get("cursor"), lambda b: b)


class MemoryStore:
    def __init__(self) -> None:
        lock = threading.RLock()
        self.agents = _Agents(lock)
        self.runs = _Runs(lock)
        self.run_events = _RunEvents(lock)
        self.checkpoints = _Checkpoints(lock)
        self._lock = lock

    def clear(self) -> None:
        with self._lock:
            for part in (self.agents, self.runs, self.run_events, self.checkpoints):
                part.rows.clear()
