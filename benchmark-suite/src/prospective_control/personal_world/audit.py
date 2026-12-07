"""Append-only causal ledger with content hashes and actor-specific projections."""
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def save_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    os.replace(temporary, path)


class Audit:
    def __init__(self, path, parent_records=()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.records = [json.loads(line) for line in self.path.read_text().splitlines()] if self.path.exists() else []
        self.index = {row["event_id"]: row for row in parent_records}
        self.index.update({row["event_id"]: row for row in self.records})
        self.lock = threading.RLock()
        self.namespace = uuid.uuid4().hex[:8]
        self.clock = time.time
        self.verify()

    def append(self, actor, kind, data, causes=(), visible=()):
        with self.lock:
            if any(ref not in self.index for ref in causes):
                raise ValueError("Audit cause is missing")
            row = {"event_id": f"e-{self.namespace}-{len(self.records):05d}", "sequence": len(self.records),
                   "wall_time": datetime.now(timezone.utc).isoformat(), "time": self.clock(),
                   "actor": actor, "kind": kind, "data": json.loads(canonical(data)),
                   "causes": list(causes), "visible_to": list(visible),
                   "previous_hash": self.records[-1]["hash"] if self.records else None}
            row["hash"] = digest(row)
            with self.path.open("a") as handle:
                handle.write(canonical(row) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            self.records.append(row)
            self.index[row["event_id"]] = row
            return row["event_id"]

    def verify(self):
        previous = None
        seen = set(self.index) - {row["event_id"] for row in self.records}
        for i, row in enumerate(self.records):
            content = {k: v for k, v in row.items() if k != "hash"}
            if row["sequence"] != i or row["previous_hash"] != previous or digest(content) != row["hash"]:
                raise ValueError("Audit hash chain is invalid")
            if row["event_id"] in seen or any(ref not in seen for ref in row["causes"]):
                raise ValueError("Audit references must precede their event")
            seen.add(row["event_id"])
            previous = row["hash"]
        return {"events": len(self.records), "head_hash": previous, "valid": True}

    def sources(self, actor, refs):
        for ref in refs:
            if ref not in self.index or actor not in self.index[ref]["visible_to"]:
                raise ValueError("Source was not visible to this actor")

    def history(self, actor):
        # Native engine events, raw model bodies, agent memory and private persona
        # are NEVER automatically forwarded as dialogue/observations.
        allowed = {"dialogue", "tool.result", "permission.grant", "permission.revoke",
                   "decision.rejected", "memory.rejected", "tool.rejected_before_execution",
                   "permission.rejected"}
        with self.lock:
            rows = list(self.index.values())
        return [{"event_id": row["event_id"], "actor": row["actor"], "kind": row["kind"],
                 "time": row["time"], "data": row["data"]}
                for row in rows
                if actor in row["visible_to"] and row["kind"] in allowed]
