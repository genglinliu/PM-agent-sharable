"""Versioned memories and explicit consent; hidden preferences confer no powers."""
import copy
import math


class Memories:
    def __init__(self, audit, actor, rows=None):
        self.audit, self.actor = audit, actor
        self.rows = copy.deepcopy(rows or {})

    def apply(self, update, model_event):
        self.audit.sources(self.actor, update["source_ids"])
        if not update["source_ids"] or not update["key"].strip() or not update["text"].strip():
            raise ValueError("A memory needs a key, text and visible sources")
        if self.actor == "user" and update["kind"] not in {"preference", "goal"}:
            raise ValueError("User memories hold preferences and intentions only")
        old = self.rows.get(update["key"])
        if update["expected_version"] != (old["version"] if old else 0):
            raise ValueError("Memory version changed")
        delay = update["review_after_seconds"]
        if delay is not None and (not math.isfinite(delay) or delay <= 0):
            raise ValueError("Memory reviews must be in the future")
        if update["key"] in update["depends_on"]:
            raise ValueError("Memory cannot depend on itself")
        for key in update["depends_on"]:
            if key not in self.rows:
                raise ValueError("Memory dependency is not yet registered")
        stack = list(update["depends_on"])
        seen = set()
        while stack:
            key = stack.pop()
            if key == update["key"]:
                raise ValueError("Memory dependency cycle")
            if key not in seen:
                seen.add(key)
                stack.extend(self.rows[key]["depends_on"])
        causes = [model_event, *update["source_ids"]]
        if old:
            causes.append(old["event_id"])
        row = {**copy.deepcopy(update), "version": update["expected_version"] + 1,
               "review_at": self.audit.clock() + delay if delay is not None else None}
        row["event_id"] = self.audit.append(self.actor, "memory.update",
            {"previous": old, "current": row}, causes, (self.actor,))
        self.rows[row["key"]] = row
        return row

    def public(self):
        return [{k: copy.deepcopy(v) for k, v in row.items()
                 if k not in {"expected_version", "review_after_seconds"}}
                for row in self.rows.values()]

    def next_review(self):
        return min((r["review_at"] for r in self.rows.values()
                    if r["status"] == "active" and r["review_at"] is not None
                    and not self.blocked(r["key"])), default=None)

    def consume_reviews(self, now):
        for row in self.rows.values():
            if (row["status"] == "active" and row["review_at"] is not None
                    and row["review_at"] <= now and not self.blocked(row["key"])):
                self.audit.append(self.actor, "memory.review_due", {"key": row["key"], "version": row["version"]},
                                  (row["event_id"],), (self.actor,))
                row["review_at"] = None

    def blocked(self, key):
        row = self.rows[key]
        return any(self.rows[p]["status"] in {"paused", "retracted"} or self.blocked(p)
                   for p in row["depends_on"])


class Permissions:
    def __init__(self, audit, rows=None):
        self.audit, self.rows = audit, copy.deepcopy(rows or {})

    def change(self, change, dialogue_id, model_id, available_tools):
        if dialogue_id is None or self.audit.index[dialogue_id]["data"]["role"] != "user":
            raise ValueError("Consent must accompany an actually delivered user message")
        if change["operation"] == "revoke":
            old = self.rows[change["grant_id"]]
            event = self.audit.append("user", "permission.revoke", {"grant_id": old["grant_id"]},
                                      (dialogue_id, model_id, old["event_id"]), ("agent", "user"))
            old.update(active=False, revoked_event_id=event)
            return old
        if not change["tools"] or not set(change["tools"]).issubset(available_tools):
            raise ValueError("Consent names unavailable tools")
        if not change["targets"] or not 0 < change["duration_seconds"] <= 86400:
            raise ValueError("Consent needs targets and a finite positive lifetime")
        row = {"tools": change["tools"], "targets": change["targets"], "active": True,
               "expires_at": self.audit.clock() + change["duration_seconds"],
               "source_id": dialogue_id}
        grant_id = self.audit.append("user", "permission.grant", row,
                                     (dialogue_id, model_id), ("agent", "user"))
        row.update(grant_id=grant_id, event_id=grant_id)
        self.rows[grant_id] = row
        return row

    def check(self, grant_id, tool, targets):
        row = self.rows.get(grant_id)
        if not row or not row["active"] or self.audit.clock() >= row["expires_at"]:
            raise PermissionError("Ask the user for explicit, unexpired permission")
        covered = all(any(scope == "*" or target == scope or
                         (scope.endswith("/*") and target.startswith(scope[:-1]))
                         for scope in row["targets"]) for target in targets)
        if tool not in row["tools"] or not covered:
            raise PermissionError("This tool/target is outside the explicit grant")
        return row

    def public(self):
        return list(copy.deepcopy(self.rows).values())
