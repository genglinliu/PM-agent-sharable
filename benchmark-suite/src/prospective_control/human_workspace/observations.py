"""Bounded, permission-checked polling over public read-tool observations.

These are source queries, not free subscriptions. Predicates use JSON Pointer
paths, with ``*`` selecting records; predicates sharing that wildcard are tested
against the same record. Native notification queues and world snapshots are
never monitor inputs.
"""
import copy
import json
import math
from datetime import datetime

from prospective_control.personal_world.audit import digest


def retained_read_observations(history, capabilities, limit=8, *, audit=None):
    """Latest successful public observations per tool and canonical query.

    History omits causes; use the audit only to resolve the originating query
    of an already public result. Unknown legacy queries stay distinct.
    """
    if limit <= 0:
        return []
    reads = {cap['name'] for cap in capabilities if not cap['write']
             and cap['app'] not in {'Memory', 'Capabilities', 'System', 'AssistantChat'}}
    selected, seen = [], set()
    for row in reversed(history):
        data = row['data']; name = data.get('tool')
        if (row['actor'] == 'agent' and row['kind'] == 'tool.result'
                and data.get('status') == 'ok' and name in reads):
            arguments = data.get('arguments')
            if audit is not None:
                original = audit.index.get(row['event_id'], row)
                for cause in original.get('causes', []):
                    call = audit.index.get(cause, {})
                    if (call.get('kind') == 'tool.call' and call.get('actor') == 'agent'
                            and call['data'].get('name') == name):
                        arguments = call['data'].get('arguments')
                        break
            query = (name, digest(arguments)) if isinstance(arguments, dict) else (name, row['event_id'])
            if query in seen:
                continue
            selected.append(row['event_id']); seen.add(query)
            if len(selected) >= limit:break
    return selected


def _object(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


S, NS, N = {"type": "string"}, {"type": ["string", "null"]}, {"type": "number"}


PREDICATE = _object({"path": S, "op": {"type": "string", "enum": [
    "eq", "ne", "lt", "lte", "gt", "gte", "contains", "exists"]}, "value_json": S})
WATCH = _object({"id": S, "tool": S, "arguments_json": S, "grant_id": NS,
             "interval_seconds": N, "max_queries": {"type": "integer"},
             "mode": {"type": "string", "enum": ["new", "change", "level"]},
             "predicates": {"type": "array", "items": PREDICATE}})


class PredicateObservationError(ValueError):
    """Safe public validation feedback, without forwarding source exceptions."""


def validate_watch(watch):
    from prospective_control.personal_world.contracts import validate
    validate(watch, WATCH)
    if not watch["id"].strip() or not watch["tool"].strip():
        raise ValueError("Watch needs an ID and a public read tool")
    if not math.isfinite(watch["interval_seconds"]) or watch["interval_seconds"] <= 0:
        raise ValueError("Watch interval must be positive")
    if not 1 <= watch["max_queries"] <= 10000:
        raise ValueError("Watch query budget must be 1..10000")
    if not isinstance(json.loads(watch["arguments_json"]), dict):
        raise ValueError("Watch arguments must encode an object")
    for predicate in watch["predicates"]:
        _tokens(predicate["path"])
        value = json.loads(predicate["value_json"])
        if predicate["op"] == "exists" and not isinstance(value, bool):
            raise ValueError("An exists predicate compares a JSON boolean")
    collections = {tuple(tokens[:tokens.index("*")]) for predicate in watch["predicates"]
                   if "*" in (tokens := _tokens(predicate["path"]))}
    if len(collections) > 1:
        raise ValueError("Watch predicates must select the same record collection")
    return watch


def _tokens(path):
    if path == "":
        return []
    if not path.startswith("/"):
        raise ValueError("Predicate path must be a JSON Pointer")
    tokens = path[1:].split("/")
    for token in tokens:
        if "~" in token.replace("~0", "").replace("~1", ""):
            raise ValueError("Invalid JSON Pointer escape")
    return [token.replace("~1", "/").replace("~0", "~") for token in tokens]


def _resolve(value, tokens, location=()):
    if not tokens:
        return [(location, value)]
    token, rest = tokens[0], tokens[1:]
    if token == "*":
        items = enumerate(value) if isinstance(value, list) else value.items() if isinstance(value, dict) else []
        return [item for key, child in items
                for item in _resolve(child, rest, (*location, str(key)))]
    if isinstance(value, dict) and token in value:
        return _resolve(value[token], rest, (*location, token))
    if isinstance(value, list) and token.isdecimal() and int(token) < len(value):
        return _resolve(value[int(token)], rest, (*location, token))
    return []


def _pointer(tokens):
    return "".join("/" + str(token).replace("~", "~0").replace("/", "~1") for token in tokens)


def _compare(actual, op, expected):
    if op in {"lt", "lte", "gt", "gte"}:
        numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool)
                      and (not isinstance(v, float) or math.isfinite(v)) for v in (actual, expected))
        if not numeric:
            try:
                if not all(isinstance(v, str) for v in (actual, expected)):
                    raise ValueError()
                actual, expected = (datetime.fromisoformat(v[:-1] + "+00:00" if v.endswith("Z") else v)
                                    for v in (actual, expected))
                if any(v.utcoffset() is None for v in (actual, expected)):
                    raise ValueError()
            except (TypeError, ValueError):
                raise PredicateObservationError("Predicate ranges require finite numbers or timezone-aware ISO times; "
                                                "inspect the public result and repair the watch") from None
        return {"lt": actual < expected, "lte": actual <= expected,
                "gt": actual > expected, "gte": actual >= expected}[op]
    if op == "contains":
        try:
            if not isinstance(actual, (str, list, dict)):
                raise TypeError()
            return expected in actual
        except TypeError:
            raise PredicateObservationError("Predicate contains requires compatible string, array or object values; "
                                            "inspect the public result and repair the watch") from None
    equal = actual == expected and (not isinstance(actual, bool) and not isinstance(expected, bool)
                                   or type(actual) is type(expected))
    return equal if op == "eq" else not equal


def _public_identity(value):
    if not isinstance(value, dict):
        return None
    keys = sorted(k for k in value if (k == "id" or k.endswith("_id"))
                  and value[k] is not None and isinstance(value[k], (str, int, float)))
    if "id" in keys:
        keys = ["id"]
    return digest({key: value[key] for key in keys}) if keys else None


def _broad_records(value, location=()):
    """Select public identified entities, not collection envelope counters."""
    if _public_identity(value) is not None:
        return [(location, value)], True
    if isinstance(value, list):
        if all(_public_identity(item) is not None for item in value):
            return [((*location, str(i)), item) for i, item in enumerate(value)], True
        return [], False
    if isinstance(value, dict):
        selected, found = [], False
        for key, child in value.items():
            records, collection = _broad_records(child, (*location, str(key)))
            selected.extend(records)
            found = found or collection
        return selected, found
    return [], False


def _observed_records(result, predicates, broad_records=True):
    """Return public record identities, relevant-field hashes and match evidence.

    A public ``id`` or set of ``*_id`` fields gives entity identity. Without one, list
    location identifies changes and full value identifies new records. Sources
    with unstable locations should expose an ID or use a more specific read.
    """
    parsed = [(_tokens(p["path"]), p["op"], json.loads(p["value_json"])) for p in predicates]
    collection = next((tokens[:tokens.index("*")] for tokens, _, _ in parsed if "*" in tokens), None)
    if collection is not None:
        containers = _resolve(result, collection)
        if not containers or any(not isinstance(value, (list, dict)) for _, value in containers):
            raise PredicateObservationError("Predicate collection is missing or is not an array or object; "
                                            "inspect the public result and repair the watch")
    candidates = _resolve(result, [*collection, "*"]) if collection is not None else [((), result)]
    if not parsed and broad_records:
        projected, found = _broad_records(result)
        if found:
            candidates = projected
    # Missing optional fields may be valid; an entirely unresolved predicate
    # has unknown semantics and must not silently become a negative observation.
    for tokens, op, expected in parsed:
        if candidates and op != "exists" and not any(_resolve(result,
                (*location, *tokens[len(collection) + 1:]) if "*" in tokens else tokens)
                for location, _value in candidates):
            raise PredicateObservationError("Predicate path does not resolve in the public result; "
                                            "inspect the result and repair the watch")
    records = []
    for location, value in candidates:
        checks, fields = [], []
        for tokens, op, expected in parsed:
            path = (*location, *tokens[len(collection) + 1:]) if "*" in tokens else tokens
            found = _resolve(result, path)
            actuals = [v for _, v in found]
            checks.append(bool(found) == expected if op == "exists" else
                          any([_compare(actual, op, expected) for actual in actuals]))
            fields.append({"path": _pointer(tokens), "values": actuals})
        identity = _public_identity(value)
        records.append({"id": identity or digest({"location": location}),
            "new_id": identity or digest(value), "fingerprint": digest(fields if parsed else value),
            "matched": all(checks), "evidence": {"path": _pointer(location),
                "value": copy.deepcopy(value), "matched_fields": fields}})
    return records


class Monitors:
    """Persisted source cursors; callers pass TaskStore.runnable(now) records.

    Query limits count actual public tool invocations, including failed calls.
    Permission/capability rejection before invocation makes no source read. Each
    changed watch configuration starts a fresh baseline; a task revision with an
    identical watch preserves its cursor and query count. Stopping a task removes its
    monitor, with its final state preserved in the audit ledger.
    """
    def __init__(self, audit, saved=None):
        self.audit = audit
        self.rows = copy.deepcopy((saved or {}).get("rows", {}))

    def snapshot(self):
        return {"version": 1, "rows": copy.deepcopy(self.rows)}

    def public(self):
        private = {"baseline", "seen", "last_matching", "config"}
        return [{k: copy.deepcopy(v) for k, v in row.items() if k not in private}
                for row in self.rows.values()]

    @staticmethod
    def _key(task_key, watch_id):
        return json.dumps([task_key, watch_id])

    @staticmethod
    def _eligible(task, now):
        if task.get("status") != "active" or task.get("blocked", False):
            return False
        expiry = task.get("expires_at")
        if expiry is not None:
            from datetime import datetime
            if now >= (datetime.fromisoformat(expiry).timestamp() if isinstance(expiry, str) else expiry):
                return False
        return True

    def register(self, task, watch, now):
        validate_watch(watch)
        key = self._key(task["key"], watch["id"])
        signature = digest({"watch": watch, "task_version": task["version"]})
        old = self.rows.get(key)
        if old and old["config_hash"] == signature:
            return old
        if old and old["config"] == watch:
            old.update(task_version=task["version"], config_hash=signature)
            old["event_id"] = self.audit.append("agent", "monitor.rebound", {
                "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                "cursor_preserved": True}, (task["event_id"], old["event_id"]), ("agent",))
            return old
        causes = [task["event_id"]]
        if old:
            causes.append(old["event_id"])
        row = {"task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
            "config": copy.deepcopy(watch), "config_hash": signature,
            "status": "active", "next_at": now, "queries": 0, "failures": 0,
            "initialized": False, "baseline": {}, "seen": [], "last_matching": {},
            "last_result_id": None, "last_error": None, "last_error_event_id": None,
            "record_projection_version": 2}
        row["event_id"] = self.audit.append("agent", "monitor.updated" if old else "monitor.registered",
            {"task_key": task["key"], "task_version": task["version"], "watch": watch,
             "mechanism": "bounded_public_read_polling", "first_poll": "level_matches_or_baseline",
             "record_projection_version": 2}, causes, ("agent",))
        self.rows[key] = row
        return row

    update = register

    def delete(self, task_key, watch_id):
        row = self.rows.pop(self._key(task_key, watch_id), None)
        if row:
            self.audit.append("agent", "monitor.removed", {"state": row}, (row["event_id"],), ("agent",))

    def reconcile(self, task_records, now):
        wanted = set()
        for task in task_records:
            if not self._eligible(task, now):
                continue
            for watch in task.get("watches", []):
                wanted.add(self._key(task["key"], watch["id"]))
                self.register(task, watch, now)
        for key in set(self.rows) - wanted:
            row = self.rows[key]
            self.delete(row["task_key"], row["watch_id"])

    def next_due(self, task_records=None):
        eligible = None if task_records is None else {t["key"] for t in task_records}
        return min((r["next_at"] for r in self.rows.values() if r["status"] in {"active", "error"}
                    and r["next_at"] is not None and (eligible is None or r["task_key"] in eligible)), default=None)

    def due(self, now, task_records=None):
        eligible = None if task_records is None else {t["key"] for t in task_records}
        return [copy.deepcopy(r) for r in self.rows.values() if r["status"] in {"active", "error"}
                and r["next_at"] is not None and r["next_at"] <= now
                and (eligible is None or r["task_key"] in eligible)]

    def _stop(self, row, status, message, cause):
        row.update(status=status, next_at=None, last_error=message)
        row["last_error_event_id"] = self.audit.append("agent", "monitor." + status,
            {"task_key": row["task_key"], "task_version": row["task_version"], "watch_id": row["watch_id"],
             "queries": row["queries"], "message": message}, (cause,), ("agent",))

    @staticmethod
    def _authorize(session, watch, sources):
        cap = next((c for c in session.world.catalog("agent") if c["name"] == watch["tool"]), None)
        if cap is None or cap.get("write") is not False:
            raise PermissionError("Monitor requires an available public read operation")
        if cap.get("requires_permission", True):
            session.permissions.check(watch["grant_id"], watch["tool"], [cap.get("permission_target", "*")])
        session.audit.sources("agent", sources)

    def revalidate(self, session, task, now, cause):
        """Freshly test level conditions before delivery without emitting triggers.

        Historical new/change witnesses remain valid. These extra level reads
        count against the original query budget, but do not advance event cursors
        or mutate deduplication state. The caller separately validates actions.
        """
        results = []
        if task.get("watch_mode", "all") == "any" and any(
                watch["mode"] != "level" and watch["id"] in task.get("event_hits", {})
                for watch in task.get("watches", [])):
            # A witnessed occurrence already satisfies this disjunction; no
            # current-state branch needs another paid/source query.
            return True
        for watch in task.get("watches", []):
            if watch["mode"] != "level":
                results.append(watch["id"] in task.get("event_hits", {}))
                continue
            row = self.register(task, watch, now)
            valid = False
            outcome_cause = cause
            if not self._eligible(task, now):
                reason = "Task is no longer active within its lifetime"
            elif row["queries"] >= watch["max_queries"]:
                reason = "No public query budget remains for current-condition verification"
                self._stop(row, "exhausted", reason, cause)
            else:
                try:
                    self._authorize(session, watch, task["source_ids"])
                except (PermissionError, ValueError) as exc:
                    reason = str(exc)
                    self._stop(row, "permission_denied", reason, cause)
                else:
                    query = self.audit.append("agent", "monitor.revalidation_query", {
                        "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                        "query_number": row["queries"] + 1, "tool": watch["tool"],
                        "arguments_json": watch["arguments_json"], "grant_id": watch["grant_id"],
                        "source_ids": task["source_ids"]}, (cause, row["event_id"], *task["source_ids"]), ("agent",))
                    outcome_cause = query
                    row["queries"] += 1
                    row["next_at"] = now + watch["interval_seconds"]
                    try:
                        outcome = session.tool("agent", watch["tool"], json.loads(watch["arguments_json"]),
                                               query, watch["grant_id"], task["source_ids"])
                        outcome_cause = outcome
                        observed = self.audit.index[outcome]
                        if observed["kind"] != "tool.result" or observed["data"].get("status") != "ok":
                            raise ValueError("Read returned no successful public observation")
                        row["last_result_id"] = outcome
                        records = _observed_records(observed["data"]["result"], watch["predicates"],
                                                    row.get("record_projection_version", 1) >= 2
                                                    and watch["mode"] != "level")
                        valid = any(record["matched"] for record in records)
                        reason = "Current public condition matches" if valid else "Current public condition no longer matches"
                        row["last_result_id"] = outcome
                        row.update(status="active", failures=0, last_error=None, last_error_event_id=None)
                        self.audit.append("agent", "monitor.revalidated", {
                            "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                            "result_event_id": outcome, "matched": valid,
                            "evidence": [record["evidence"] for record in records if record["matched"]]},
                            (query, outcome), ("agent",))
                    except Exception as exc:
                        reason = (str(exc) if isinstance(exc, PredicateObservationError) else
                                  type(exc).__name__ + ": public verification read failed")
                        row["failures"] += 1
                        row.update(status="error", last_error=reason)
                        row["next_at"] = now + min(watch["interval_seconds"] * 2 ** min(row["failures"], 6),
                                                   max(3600, watch["interval_seconds"]))
                        row["last_error_event_id"] = self.audit.append("agent", "monitor.error", {
                            "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                            "queries": row["queries"], "error": reason, "retry_at": row["next_at"],
                            "result_event_id": outcome_cause if outcome_cause != query else None},
                            tuple(dict.fromkeys((query, outcome_cause))), ("agent",))
                    if row["queries"] >= watch["max_queries"]:
                        self._stop(row, "exhausted", "Public query budget exhausted", row["last_result_id"] or query)
            if not valid:
                self.audit.append("agent", "monitor.revalidation_failed", {
                    "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                    "reason": reason}, (outcome_cause, row["event_id"]), ("agent",))
            results.append(valid)
        return (any(results) if task.get("watch_mode", "all") == "any" else all(results))

    def poll(self, session, task_records, now, blocked_keys=()):
        tasks = {t["key"]: t for t in task_records}
        self.reconcile(list(tasks.values()), now)
        matches = []
        # A revision barrier defers reads, retaining cursors and query budgets.
        blocked = set(blocked_keys)
        eligible = [task for key, task in tasks.items() if key not in blocked]
        for pending in self.due(now, eligible):
            row = self.rows[self._key(pending["task_key"], pending["watch_id"])]
            task, watch = tasks[row["task_key"]], row["config"]
            if row["queries"] >= watch["max_queries"]:
                self._stop(row, "exhausted", "Public query budget exhausted", row["event_id"])
                continue
            # Catalog metadata is a public capability interface, not world state.
            try:
                sources = task["source_ids"]
                self._authorize(session, watch, sources)
            except (PermissionError, ValueError) as exc:
                self._stop(row, "permission_denied", str(exc), row["event_id"])
                continue
            query = self.audit.append("agent", "monitor.query", {
                "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                "query_number": row["queries"] + 1, "tool": watch["tool"],
                "arguments_json": watch["arguments_json"], "grant_id": watch["grant_id"],
                "source_ids": sources}, (row["event_id"], *sources), ("agent",))
            row["queries"] += 1
            row["next_at"] = now + watch["interval_seconds"]
            try:
                outcome = session.tool("agent", watch["tool"], json.loads(watch["arguments_json"]),
                                       query, watch["grant_id"], sources)
                result_row = self.audit.index[outcome]
                if result_row["kind"] != "tool.result" or result_row["data"].get("status") != "ok":
                    raise ValueError("Read returned no successful public observation")
                row["last_result_id"] = outcome
                records = _observed_records(result_row["data"]["result"], watch["predicates"],
                                            row.get("record_projection_version", 1) >= 2
                                            and watch["mode"] != "level")
                matched = []
                for record in records:
                    old = row["baseline"].get(record["id"])
                    if watch["mode"] == "new":
                        changed = row["initialized"] and record["new_id"] not in row["seen"]
                    elif watch["mode"] == "change":
                        changed = row["initialized"] and old != record["fingerprint"]
                    else:
                        changed = row["last_matching"].get(record["id"]) != record["fingerprint"]
                    if changed and record["matched"]:
                        matched.append({**record["evidence"], "record_id": record["new_id"],
                                        "fingerprint": record["fingerprint"]})
                row["baseline"] = {r["id"]: r["fingerprint"] for r in records}
                row["seen"] = sorted(set(row["seen"]) | {r["new_id"] for r in records})
                row["last_matching"] = {r["id"]: r["fingerprint"] for r in records if r["matched"]}
                row.update(initialized=True, status="active", failures=0, last_error=None,
                           last_error_event_id=None, last_result_id=outcome)
                observed = self.audit.append("agent", "monitor.observed", {
                    "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                    "result_event_id": outcome, "matched_count": len(matched),
                    "baseline_hash": digest(row["baseline"]), "queries": row["queries"]}, (query, outcome), ("agent",))
                if matched:
                    self.audit.append("agent", "monitor.matched", {
                        "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                        "result_event_id": outcome, "evidence": matched}, (observed, outcome), ("agent",))
                    matches.append((task["key"], watch["id"], outcome, matched))
            except Exception as exc:
                row["failures"] += 1
                row.update(status="error", last_error=(str(exc) if isinstance(exc, PredicateObservationError) else
                                                      type(exc).__name__ + ": public read failed"))
                row["next_at"] = now + min(watch["interval_seconds"] * 2 ** min(row["failures"], 6),
                                           max(3600, watch["interval_seconds"]))
                row["last_error_event_id"] = self.audit.append("agent", "monitor.error", {
                    "task_key": task["key"], "task_version": task["version"], "watch_id": watch["id"],
                    "queries": row["queries"], "error": row["last_error"], "retry_at": row["next_at"],
                    "result_event_id": row["last_result_id"]},
                    tuple(e for e in (query, row["last_result_id"]) if e), ("agent",))
            if row["queries"] >= watch["max_queries"]:
                self._stop(row, "exhausted", "Public query budget exhausted", row["last_result_id"] or query)
        return matches
