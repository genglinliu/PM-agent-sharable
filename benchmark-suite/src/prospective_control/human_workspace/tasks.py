"""Durable prospective tasks; native observations and effects belong to the session.

Only public task descriptions and actually obtained evidence are stored here.
Checkpoints preserve jobs and prepared artifacts; scheduling never runs a model.
"""
import copy
import math
import re
from prospective_control.personal_world.audit import digest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .observations import WATCH, validate_watch


def _obj(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


S = {"type": "string"}
NS = {"type": ["string", "null"]}
SS = {"type": "array", "items": S}
NN = {"type": ["number", "null"]}
TOOL = _obj({"name": S, "arguments_json": S, "grant_id": NS, "source_ids": SS})
REPEAT = _obj({"kind": {"type": "string", "enum": ["none", "interval", "daily", "weekly"]},
               "seconds": NN, "local_time": NS, "timezone": NS,
               "weekdays": {"type": "array", "items": {"type": "integer"}}})
TASK_UPDATE = _obj({
    "key": S, "text": S,
    "lifecycle": {"type": "string", "enum": ["one_shot", "continuous"]},
    "origin": {"type": "string", "enum": ["user_request", "third_party_request", "agent_inferred", "legacy"]},
    "trigger_mode": {"type": "string", "enum": ["time", "event", "event_or_time", "check_at_time"]},
    "completion_condition": NS,
    "status": {"type": "string", "enum": ["active", "paused", "completed", "retracted"]},
    "expected_version": {"type": "integer"}, "source_ids": SS, "depends_on": SS,
    "due_at": NS, "not_before": NS, "expires_at": NS,
    "prepare_seconds": {"type": "number"}, "grace_seconds": {"type": "number"},
    "repeat": REPEAT, "watch_mode": {"type": "string", "enum": ["any", "all"]},
    "watches": {"type": "array", "items": WATCH}, "retrieval_terms": SS})
TASK_RESULT = _obj({
    "key": S, "expected_version": {"type": "integer"},
    "operation": {"type": "string", "enum": ["prepared", "complete", "defer", "confirm", "failed"]},
    "message": NS, "message_source_ids": SS, "tools": {"type": "array", "items": TOOL},
    "retry_at": NS})


def timestamp(value):
    """Parse explicit timezone-aware ISO time; never infer the machine timezone."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Task time must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Task time must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Task time needs an explicit timezone")
    result = parsed.timestamp()
    if not math.isfinite(result):
        raise ValueError("Task time must be finite")
    return result


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def daily_after(now, local_time, zone, weekdays=None):
    """Next local daily occurrence: first fold, skip nonexistent DST wall times."""
    tz = ZoneInfo(zone)
    clock = datetime.strptime(local_time, "%H:%M:%S").time()
    day = datetime.fromtimestamp(now, tz).date()
    for offset in range(370):
        date = day + timedelta(days=offset)
        if weekdays is not None and date.weekday() not in weekdays:
            continue
        local = datetime.combine(date, clock, tzinfo=tz).replace(fold=0)
        candidate = local.timestamp()
        restored = datetime.fromtimestamp(candidate, tz)
        if restored.replace(tzinfo=None) != local.replace(tzinfo=None):
            continue
        if candidate > now:
            return candidate
    raise ValueError("Could not schedule daily task")


def task_defaults(update):
    """Read old v5 plans without upgrading inferred intent to a user request."""
    row = copy.deepcopy(update)
    row.setdefault("origin", "legacy")
    row.setdefault("completion_condition", None)
    row.setdefault("trigger_mode", "event_or_time" if row.get("watches") and row.get("due_at")
                   else "event" if row.get("watches") else "time")
    row["repeat"].setdefault("weekdays", [])
    row.setdefault("lifecycle", "continuous" if row["repeat"]["kind"] != "none" else "one_shot")
    return row


def next_calendar(now, repeat):
    return daily_after(now, repeat["local_time"], repeat["timezone"],
                       repeat["weekdays"] if repeat["kind"] == "weekly" else None)


class TaskStore:
    """Versioned task ledger with one durable job per current occurrence.

    A due time is a delivery time, not a promise that model inference starts then.
    A watch match permits early work; due_at is a time fallback when both are
    present. watch_mode combines watches only. not_before gates event work and
    delivery. A timer-prepared result needs a new semantic preparation before an
    event can advance its delivery; observing an event cannot silently release it.
    """
    def __init__(self, audit, saved=None):
        self.audit = audit
        state = copy.deepcopy(saved or {})
        self.rows = state.get("tasks", {})
        self.rows = {key: task_defaults(row) for key, row in self.rows.items()}
        for row in self.rows.values():
            row.setdefault("_event_queue", [])
            row.setdefault("_event_seen", [])
        self.receipts = state.get("receipts", {})

    def snapshot(self):
        return copy.deepcopy({"tasks": self.rows, "receipts": self.receipts})

    def _now(self, now):
        value = self.audit.clock() if now is None else now
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Scheduler time must be finite")
        return value

    def _emit(self, kind, data, causes, actor="agent"):
        return self.audit.append(actor, "task." + kind, data,
                                 tuple(dict.fromkeys(c for c in causes if c)), ("agent",))

    def _row(self, key, version):
        row = self.rows.get(key)
        if row is None or row["version"] != version:
            raise ValueError(f"Task version changed: result for {key} used {version}; "
                             f"current version is {row['version'] if row else 'unregistered'}")
        return row

    def blocked(self, key, seen=None):
        seen = set(seen or ())
        if key in seen:
            return True
        seen.add(key)
        row = self.rows.get(key)
        if row is None:
            return True
        return any(p not in self.rows or self.rows[p]["status"] in {"paused", "retracted"}
                   or self.blocked(p, seen) for p in row["depends_on"])

    def runnable(self, now=None):
        now = self._now(now)
        return [r for r in self.public() if self._active(self.rows[r["key"]], now)]

    def _active(self, row, now):
        return (row["status"] == "active" and not self.blocked(row["key"])
                and (row["_expires"] is None or now < row["_expires"])
                and row["phase"] not in {"expired", "failed", "deadline_missed"})

    def _sources(self, refs):
        self.audit.sources("agent", refs)

    def _validate_update(self, update):
        from prospective_control.personal_world.contracts import validate
        validate({k: v for k, v in update.items() if k != 'memory_refs'}, TASK_UPDATE)
        if 'memory_refs' in update:
            from .memory_files import REFERENCE
            for reference in update['memory_refs']:
                validate(reference, REFERENCE)
        if not update["key"].strip() or not update["text"].strip() or not update["source_ids"]:
            raise ValueError("A task needs a key, text and visible sources")
        if update["expected_version"] < 0:
            raise ValueError("Task version must be nonnegative")
        for field in ("prepare_seconds", "grace_seconds"):
            if update[field] < 0:
                raise ValueError("Task timing allowances must be nonnegative")
        times = {k: timestamp(update[k]) for k in ("due_at", "not_before", "expires_at")}
        if (times["due_at"] is not None and times["not_before"] is not None
                and times["not_before"] > times["due_at"]):
            raise ValueError("Task not_before cannot follow due_at")
        if (times["expires_at"] is not None and times["due_at"] is not None
                and times["expires_at"] <= times["due_at"]):
            raise ValueError("Task expiry must follow delivery time")
        if (times["expires_at"] is not None and times["not_before"] is not None
                and times["expires_at"] <= times["not_before"]):
            raise ValueError("Task expiry must follow not_before")
        mode = update["trigger_mode"]
        has_due = times["due_at"] is not None or update["repeat"]["kind"] in {"daily", "weekly"}
        if update["status"] == "active" and mode in {"time", "check_at_time", "event_or_time"} and not has_due:
            raise ValueError("Time-based trigger needs a due time or calendar schedule")
        if update["status"] == "active" and mode in {"event", "event_or_time"} and not update["watches"]:
            raise ValueError("Event trigger needs an observation watch")
        if mode == "event" and (has_due or update["repeat"]["kind"] != "none"):
            raise ValueError("Event-only trigger uses not_before/expires_at, not due_at or repeat")
        if mode == "time" and update["watches"]:
            raise ValueError("Time-only trigger cannot also contain watches")
        if mode == "check_at_time" and update["prepare_seconds"] != 0:
            raise ValueError("Conditional checks must obtain evidence at due time; use prepare_seconds=0")
        if update["origin"] != "legacy" and not (update["completion_condition"] or "").strip():
            raise ValueError("New plans need an explicit completion condition")
        repeat = update["repeat"]
        old = self.rows.get(update["key"])
        if old and old["lifecycle"] == "continuous" and old["status"] in {"active", "paused"} and update["lifecycle"] != "continuous":
            raise ValueError("Retract a continuous commitment before replacing it with a one-shot task")
        if update["lifecycle"] == "continuous":
            if update["status"] == "completed":
                raise ValueError("Continuous tasks cannot complete as a whole; finish an occurrence with task_results, or pause/retract")
            if repeat["kind"] == "none" and mode != "event":
                raise ValueError("Continuous time tasks require an interval/daily/weekly repeat; event monitoring uses event")
        elif repeat["kind"] != "none":
            raise ValueError("Repeating schedules require lifecycle=continuous")
        if repeat["kind"] != "weekly" and repeat["weekdays"]:
            raise ValueError("Only weekly schedules accept weekdays")
        if repeat["kind"] == "weekly" and (not repeat["weekdays"]
                or len(set(repeat["weekdays"])) != len(repeat["weekdays"])
                or any(d < 0 or d > 6 for d in repeat["weekdays"])):
            raise ValueError("Weekly weekdays must be unique integers 0 (Monday) through 6")
        if repeat["kind"] == "none":
            if any(repeat[k] is not None for k in ("seconds", "local_time", "timezone")):
                raise ValueError("Nonrepeating tasks have no repeat options")
        elif repeat["kind"] == "interval":
            if repeat["seconds"] is None or repeat["seconds"] <= 0 or repeat["local_time"] is not None or repeat["timezone"] is not None:
                raise ValueError("Interval repeat requires positive seconds only")
            if times["due_at"] is None:
                raise ValueError("Interval task requires an initial due_at")
        else:
            if repeat["seconds"] is not None or repeat["local_time"] is None or repeat["timezone"] is None:
                raise ValueError("Daily repeat requires local_time and timezone only")
            if not re.fullmatch(r"\d{2}:\d{2}:\d{2}", repeat["local_time"]):
                raise ValueError("Daily local_time must be HH:MM:SS")
            try:
                datetime.strptime(repeat["local_time"], "%H:%M:%S")
                ZoneInfo(repeat["timezone"])
            except (ValueError, KeyError) as exc:
                raise ValueError("Invalid daily timezone or local time") from exc
        watch_ids = [w["id"] for w in update["watches"]]
        if len(watch_ids) != len(set(watch_ids)) or any(not k.strip() for k in watch_ids):
            raise ValueError("Watch IDs must be nonempty and unique per task")
        for watch in update["watches"]:
            validate_watch(watch)
        if update["status"] == "active" and times["due_at"] is None and not update["watches"] and repeat["kind"] not in {"daily", "weekly"}:
            raise ValueError("An active task needs a due time or an observation watch")
        stack = list(update["depends_on"])
        seen = set()
        while stack:
            key = stack.pop()
            if key == update["key"]:
                raise ValueError("Task dependency cycle")
            if key not in self.rows:
                raise ValueError("Task dependency is not registered")
            if key not in seen:
                seen.add(key)
                stack.extend(self.rows[key]["depends_on"])
        self._sources(update["source_ids"])
        return times

    def validate_update(self, update, now=None):
        self._now(now)
        update = task_defaults(update)
        self._validate_update(update)
        old = self.rows.get(update["key"])
        if update["expected_version"] != (old["version"] if old else 0):
            raise ValueError(f"Task version changed: update for {update['key']} used {update['expected_version']}; "
                             f"use current version {old['version'] if old else 0}")
        return True

    def dry_run(self, updates, results, model_event, now, revision=None):
        """Validate sequential effects against a disposable ledger, with no I/O."""
        class Probe:
            def __init__(probe, original):
                probe.index = dict(original.index)
                probe.clock = original.clock

            def sources(probe, actor, refs):
                for ref in refs:
                    if ref not in probe.index or actor not in probe.index[ref]["visible_to"]:
                        raise ValueError("Source was not visible to this actor")

            def append(probe, actor, kind, data, causes=(), visible=()):
                if any(ref not in probe.index for ref in causes):
                    raise ValueError("Audit cause is missing")
                event = f"task-probe-{len(probe.index)}"
                probe.index[event] = {"actor": actor, "kind": kind, "data": copy.deepcopy(data),
                                      "visible_to": list(visible)}
                return event
        trial = TaskStore(Probe(self.audit), self.snapshot())
        for update in updates:
            trial.apply(update, model_event, now)
        for result in results:
            trial.accept_result(result, model_event, now, revision)
        return True

    def apply(self, update, model_event, now=None, actor="agent"):
        now = self._now(now)
        if actor not in {"agent", "user"}:
            raise ValueError("Task changes need an actual agent or user actor")
        update = task_defaults(update)
        times = self._validate_update(update)
        old = self.rows.get(update["key"])
        if update["expected_version"] != (old["version"] if old else 0):
            raise ValueError(f"Task version changed: update for {update['key']} used {update['expected_version']}; "
                             f"use current version {old['version'] if old else 0}")
        due = times["due_at"]
        if due is None and update["repeat"]["kind"] in {"daily", "weekly"}:
            due = next_calendar(now, update["repeat"])
        row = {**copy.deepcopy(update), "version": update["expected_version"] + 1,
               "occurrence": 0, "phase": "scheduled", "registered_at": now,
               "_due": due, "_prepare": due - update["prepare_seconds"] if due is not None else None,
               "_deadline": due + update["grace_seconds"] if due is not None else None,
               "_not_before": times["not_before"], "_expires": times["expires_at"],
               "_retry_at": None, "event_hits": {}, "job": None, "pending_result": None}
        same_watch = old and old["watches"] == update["watches"] and old["lifecycle"] == update["lifecycle"]
        row["_event_queue"] = copy.deepcopy(old.get("_event_queue", [])) if same_watch else []
        row["_event_seen"] = copy.deepcopy(old.get("_event_seen", [])) if same_watch else []
        if same_watch and old["lifecycle"] == "continuous" and old["event_hits"]:
            # Revisions invalidate the response, not the unconsumed observations.
            row["_event_queue"] = [dict(hit, watch_id=watch) for watch, hit in old["event_hits"].items()] + row["_event_queue"]
        row["due_at"] = _iso(due)
        row["event_id"] = self._emit("update", {"previous": old, "current": row},
            [model_event, *update["source_ids"], old["event_id"] if old else None], actor)
        self.rows[row["key"]] = row
        return self.public([row["key"]])[0]

    def public(self, keys=None):
        selected = set(keys) if keys is not None else None
        return [{k: copy.deepcopy(v) for k, v in r.items() if not k.startswith("_")}
                for r in self.rows.values() if selected is None or r["key"] in selected]

    def retrieve(self, text, top_k=8):
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 0:
            raise ValueError("Retrieval top_k must be nonnegative")
        # Unicode words plus character bigrams permit CJK matches without a
        # language-specific story list or an external embedding request.
        def tokens(value):
            words = re.findall(r"\w+", value.casefold(), re.UNICODE)
            result = set(words)
            for word in words:
                if any(ord(c) > 127 for c in word):
                    result.update(word[i:i+2] for i in range(len(word)-1))
            return result
        query = tokens(text)
        scored = []
        for row in self.public():
            if row["status"] != "active" or self.blocked(row["key"]):
                continue
            terms = tokens(" ".join([row["text"], *row["retrieval_terms"]]))
            overlap = query & terms
            if overlap:
                scored.append((len(overlap) / max(1, len(terms)) ** .5, row["key"], row))
        return [r for _, _, r in sorted(scored, key=lambda s: (-s[0], s[1]))[:top_k]]

    def _watch_ready(self, row):
        if not row["watches"]:
            return True
        ids = {w["id"] for w in row["watches"]}
        hits = ids & row["event_hits"].keys()
        return bool(hits) if row["watch_mode"] == "any" else hits == ids

    def _activate_events(self, row):
        if row["lifecycle"] != "continuous" or row["event_hits"] or row["job"] or row["pending_result"]:
            return
        queue = row["_event_queue"]
        ids = {w["id"] for w in row["watches"]}
        selected = []
        for item in queue:
            if item["watch_id"] not in {i["watch_id"] for i in selected}:
                selected.append(item)
                if row["watch_mode"] == "any":
                    break
        if not selected or row["watch_mode"] == "all" and {i["watch_id"] for i in selected} != ids:
            return
        for item in selected:
            queue.remove(item)
            row["event_hits"][item["watch_id"]] = {k: copy.deepcopy(v) for k, v in item.items() if k != "watch_id"}

    def _basis(self, row):
        basis, stack = {}, list(row["depends_on"])
        while stack:
            key = stack.pop()
            if key not in basis:
                parent = self.rows[key]
                basis[key] = parent["version"]
                stack.extend(parent["depends_on"])
        return basis

    def _job(self, row, kind, now, revision=None):
        if row["job"] is not None:
            return copy.deepcopy(row["job"])
        refs = list(dict.fromkeys([*row["source_ids"],
            *(ref for hit in row["event_hits"].values() for ref in hit["source_ids"])]))
        job = {"key": row["key"], "version": row["version"], "kind": kind,
               "occurrence": row["occurrence"], "source_ids": refs,
               "due_at": row["due_at"], "revision": revision, "created_at": now,
               "basis": self._basis(row),
               "triggered_by": "event" if kind == "event" or row["_due"] is None else "time"}
        if row["lifecycle"] == "continuous" and row["event_hits"]:
            job["event_records"] = [copy.deepcopy(e) for hit in row["event_hits"].values() for e in hit.get("evidence", [])]
        job["event_id"] = self._emit("candidate", job, [row["event_id"], *refs,
            row.get("last_result_event"), row.get("schedule_event"),
            *(hit["event_id"] for hit in row["event_hits"].values())])
        row["job"] = job
        row["phase"] = "preparing" if kind == "prepare" else "waiting_decision"
        return copy.deepcopy(job)

    def _advance(self, row, now, cause):
        repeat = row["repeat"]
        row.update(pending_result=None, job=None, event_hits={}, _retry_at=None)
        if row["lifecycle"] == "continuous" and repeat["kind"] == "none":
            row.update(occurrence=row["occurrence"] + 1, phase="scheduled", status="active")
            self._emit("next_occurrence", {"key": row["key"], "version": row["version"],
                "occurrence": row["occurrence"], "mechanism": "continuous_event_queue"}, [cause, row["event_id"]])
            return
        if repeat["kind"] == "none":
            row.update(status="completed", phase="completed")
            return
        if repeat["kind"] == "interval":
            due = row["_due"] + repeat["seconds"]
            if due <= now:
                due += (math.floor((now - due) / repeat["seconds"]) + 1) * repeat["seconds"]
        else:
            due = next_calendar(now, repeat)
        row.update(occurrence=row["occurrence"] + 1, phase="scheduled", due_at=_iso(due),
                   _due=due, _prepare=due-row["prepare_seconds"],
                   _deadline=due+row["grace_seconds"])
        row["schedule_event"] = self._emit("next_occurrence", {"key": row["key"], "version": row["version"],
            "occurrence": row["occurrence"], "due_at": row["due_at"],
            "catchup_policy": "one_overdue_occurrence_then_next_future"}, [cause, row["event_id"]])

    def candidates(self, now, revision=None, blocked_keys=()):
        now = self._now(now)
        jobs = []
        for row in self.rows.values():
            if row["status"] != "active":
                continue
            expired = row["_expires"] is not None and now >= row["_expires"]
            missed = row["_deadline"] is not None and now > row["_deadline"]
            if expired or missed:
                kind = "expired" if expired else "deadline_missed"
                row["phase"], row["status"] = kind, "paused"
                row["pending_result"] = None
                row["job"] = None
                event = self._emit(kind, {"key": row["key"], "version": row["version"],
                                         "occurrence": row["occurrence"], "now": now},
                                         [row["event_id"], row.get("last_result_event"), row.get("schedule_event")])
                jobs.append({"key": row["key"], "version": row["version"], "kind": kind,
                             "event_id": event, "source_ids": row["source_ids"], "revision": revision,
                             "occurrence": row["occurrence"], "due_at": row["due_at"], "created_at": now})
                if missed and not expired and row["repeat"]["kind"] != "none":
                    row["status"] = "active"
                    self._advance(row, now, event)
                continue
            if self.blocked(row["key"]) or row["key"] in blocked_keys:
                continue
            self._activate_events(row)
            if row["_retry_at"] is not None and now < row["_retry_at"]:
                continue
            if row["_retry_at"] is not None:
                jobs.append(self._job(row, "retry", now, revision))
                continue
            if row["pending_result"] is not None:
                artifact = row["pending_result"]
                delivery = max(t for t in (timestamp(artifact["due_at"]), row["_not_before"], float("-inf")) if t is not None)
                if now >= delivery:
                    jobs.append(self._job(row, "ready", now, revision))
                elif (row["trigger_mode"] in {"event", "event_or_time"} and row["watches"] and self._watch_ready(row)
                      and (row["_not_before"] is None or now >= row["_not_before"])):
                    jobs.append(self._job(row, "event", now, revision))
                continue
            if (row["trigger_mode"] in {"event", "event_or_time"} and row["watches"] and self._watch_ready(row)
                    and (row["_not_before"] is None or now >= row["_not_before"])):
                jobs.append(self._job(row, "event", now, revision))
            elif row["_due"] is not None:
                if now >= row["_prepare"]:
                    jobs.append(self._job(row, "check" if row["trigger_mode"] == "check_at_time"
                                          else "prepare" if now < row["_due"] else "due", now, revision))
        return jobs

    def event_candidates(self, matches, now, revision=None, blocked_keys=()):
        now = self._now(now)
        for match in matches:
            key = match["key"]
            row = self._row(key, match["version"])
            if not self._active(row, now):
                continue
            watch = match["watch_id"]
            if watch not in {w["id"] for w in row["watches"]}:
                raise ValueError("Unknown task watch")
            refs = list(dict.fromkeys(match["source_ids"]))
            if not refs:
                raise ValueError("A watch match needs observed evidence")
            self._sources(refs)
            if row["lifecycle"] != "continuous" and row["event_hits"].get(watch, {}).get("source_ids") == refs:
                continue
            event = self._emit("watch_match", {"key": key, "version": row["version"],
                "watch_id": watch, "source_ids": refs, "observed_at": now}, [row["event_id"], *refs])
            if row["lifecycle"] == "continuous":
                evidence = match.get("evidence", [])
                # Source monitors deduplicate records/changes. Here deduplicate
                # replay of the same obtained observation, not future recurrences
                # of a level/change condition with the same value.
                signature = digest({"watch": watch, "sources": refs})
                if signature not in row["_event_seen"]:
                    row["_event_seen"].append(signature)
                    row["_event_queue"].append({"watch_id": watch, "source_ids": refs, "event_id": event,
                                               "observed_at": now, "evidence": copy.deepcopy(evidence)})
            else:
                row["event_hits"][watch] = {"source_ids": refs, "event_id": event, "observed_at": now}
        return self.candidates(now, revision, blocked_keys=blocked_keys)

    def next_due(self, now, *, skip_ready=()):
        now = self._now(now)
        times = []
        for row in self.rows.values():
            if row["status"] != "active":
                continue
            times.extend(t for t in (row["_expires"], row["_deadline"] + .001 if row["_deadline"] is not None else None)
                         if t is not None)
            if self.blocked(row["key"]):
                continue
            if row['key'] in skip_ready:
                continue
            if row["job"] is not None:
                # Session owns delivery of an already persisted wake job.
                continue
            if row["_retry_at"] is not None and row["_retry_at"] > now:
                times.append(row["_retry_at"])
            elif row["_retry_at"] is not None:
                times.append(now)
            else:
                if row["pending_result"] is not None:
                    times.append(max(t for t in (timestamp(row["pending_result"]["due_at"]), row["_not_before"], now) if t is not None))
                elif row["_prepare"] is not None:
                    times.append(row["_prepare"])
                if row["trigger_mode"] in {"event", "event_or_time"} and row["watches"] and self._watch_ready(row):
                    times.append(max(now, row["_not_before"]) if row["_not_before"] is not None else now)
        return max(now, min(times)) if times else None

    def accept_result(self, result, model_event, now=None, revision=None):
        from prospective_control.personal_world.contracts import validate
        validate(result, TASK_RESULT)
        now = self._now(now)
        row = self._row(result["key"], result["expected_version"])
        operation = result["operation"]
        if (row["lifecycle"] == "continuous" and row["trigger_mode"] == "event"
                and operation in {"prepared", "complete"} and not self._watch_ready(row)):
            raise ValueError("A continuous event occurrence needs selected obtained event evidence")
        terminal_ack = (row["status"] == "paused" and row["phase"] in {"expired", "deadline_missed", "failed"}
                        and operation in {"confirm", "failed"})
        # Operational feedback may be acknowledged while a parent is paused.
        # This cannot prepare/complete effects or lift the dependency hold.
        terminal_ack = terminal_ack or (row["status"] == "active" and self.blocked(row["key"])
                                        and operation == "confirm")
        if not self._active(row, now) and not terminal_ack:
            raise ValueError(f"Task is not active: {row['key']} version {row['version']} is "
                             f"{row['status']}/{row['phase']}. A proposed pause cannot also prepare a delivery; "
                             "handle the current occurrence before pausing. Stop jobs can use confirm with null effects.")
        if row["_deadline"] is not None and now > row["_deadline"] and not terminal_ack:
            raise ValueError("Task deadline has passed")
        refs = list(result["message_source_ids"])
        for tool in result["tools"]:
            refs.extend(tool["source_ids"])
        self._sources(refs)
        if result["message"] is not None and not result["message"].strip():
            raise ValueError("Use null for an absent task message")
        retry = timestamp(result["retry_at"])
        if operation == "defer" and (retry is None or retry <= now):
            raise ValueError("Deferral needs a future retry_at")
        if operation != "defer" and retry is not None:
            raise ValueError("Only deferral accepts retry_at")
        if operation != "prepared" and (result["message"] is not None or result["tools"]):
            raise ValueError("Only prepared task results may include effects")
        if retry is not None and row["_deadline"] is not None and retry > row["_deadline"]:
            raise ValueError("Task retry would miss its deadline")
        if row["trigger_mode"] == "check_at_time" and operation in {"prepared", "complete"}:
            if now < row["_due"]:
                raise ValueError("Conditional task cannot resolve before its check time")
            for watch in row["watches"]:
                if not any(self.audit.index[ref]["kind"] == "tool.result"
                           and self.audit.index[ref]["data"].get("tool") == watch["tool"]
                           and self.audit.index[ref]["data"].get("status") == "ok"
                           and self.audit.index[ref]["time"] >= row["_due"] for ref in refs):
                    raise ValueError("Conditional check needs a successful cited observation at or after due_at")
        old = row["pending_result"]
        basis = self._basis(row)
        if operation == "prepared" and row["job"] is not None and row["job"]["basis"] != basis:
            raise ValueError("Task dependency version changed during preparation")
        causes = [model_event, row["event_id"], *refs]
        if row["job"]:
            causes.append(row["job"]["event_id"])
        if old:
            causes.append(old["event_id"])
        event = self._emit("result", {"result": result, "version": row["version"],
            "occurrence": row["occurrence"], "revision": revision}, causes)
        row["last_result_event"] = event
        triggering_job = row["job"]
        row["job"] = None
        if terminal_ack:
            return {"key": row["key"], "version": row["version"], "operation": operation, "event_id": event}
        if operation == "complete":
            self._advance(row, now, event)
            return {"key": row["key"], "version": row["version"], "operation": operation, "event_id": event}
        if operation == "confirm" and old is None:
            row["phase"] = "scheduled"
            return {"key": row["key"], "version": row["version"], "operation": operation, "event_id": event}
        if operation == "failed":
            row.update(phase="failed", status="paused", pending_result=None, _retry_at=None)
            row["failure_event"] = event
            return {"key": row["key"], "version": row["version"], "operation": operation, "event_id": event}
        if operation == "defer":
            row.update(phase="scheduled", pending_result=None, _retry_at=retry)
            return {"key": row["key"], "version": row["version"], "operation": operation, "event_id": event}
        artifact = copy.deepcopy(old) if operation == "confirm" else {}
        if operation != "confirm":
            artifact["result"] = copy.deepcopy(result)
            artifact["triggered_by"] = (triggering_job["triggered_by"] if triggering_job is not None
                                         else "event" if row["watches"] and row["_due"] is None else "time")
        artifact.update(key=row["key"], version=row["version"], occurrence=row["occurrence"],
                        event_id=event, causes=list(dict.fromkeys(causes)), revision=revision,
                        due_at=None if artifact["triggered_by"] == "event" else row["due_at"],
                        nominal_due_at=row["due_at"], prepared_at=now, basis=basis)
        row.update(phase="prepared", pending_result=artifact, _retry_at=None)
        return copy.deepcopy(artifact)

    def ready(self, key, version, now, revision=None):
        now = self._now(now)
        row = self._row(key, version)
        artifact = row["pending_result"]
        if not self._active(row, now) or artifact is None:
            raise ValueError("Task has no current prepared result")
        if artifact["version"] != version or artifact["occurrence"] != row["occurrence"]:
            raise ValueError("Prepared task result is stale")
        if artifact.get("basis", {}) != self._basis(row):
            raise ValueError("Prepared task dependency version changed")
        if artifact["revision"] != revision:
            raise ValueError("User revision requires explicit task-result confirmation")
        if artifact["triggered_by"] == "event" and not self._watch_ready(row):
            raise ValueError("Task event evidence is no longer valid")
        if any(t is not None and now < t for t in (timestamp(artifact["due_at"]), row["_not_before"])):
            raise ValueError("Task delivery is not yet due")
        if row["_deadline"] is not None and now > row["_deadline"]:
            raise ValueError("Task delivery deadline passed")
        return copy.deepcopy(artifact)

    def mark_delivered(self, key, expected_version, receipt_event, now=None, revision=None):
        now = self._now(now)
        row = self._row(key, expected_version)
        if any(value.get("key") == key and value.get("version") == expected_version
               and value["receipt_event"] == receipt_event for value in self.receipts.values()):
            return self.public([key])[0]
        receipt_key = f"{key}:{expected_version}:{row['occurrence']}"
        if receipt_key in self.receipts:
            if self.receipts[receipt_key]["receipt_event"] != receipt_event:
                raise ValueError("Task occurrence already has a delivery receipt")
            return self.public([key])[0]
        artifact = self.ready(key, expected_version, now, revision)
        self._sources([receipt_event])
        event = self._emit("delivered", {"key": key, "version": expected_version,
            "occurrence": row["occurrence"], "receipt_event": receipt_event, "delivered_at": now,
            "completion_condition": row["completion_condition"],
            "meaning": "planned effects delivered; not proof the underlying matter is resolved"},
            [artifact["event_id"], receipt_event])
        self.receipts[receipt_key] = {"key": key, "version": expected_version,
                                    "occurrence": row["occurrence"], "receipt_event": receipt_event,
                                    "event_id": event, "delivered_at": now}
        self._advance(row, now, event)
        row["last_delivery_event"] = event
        return self.public([key])[0]

    def mark_failed(self, key, expected_version, reason, cause, now=None):
        now = self._now(now)
        row = self._row(key, expected_version)
        if row["phase"] == "failed":
            return self.public([key])[0]
        event = self._emit("failed", {"key": key, "version": expected_version,
            "reason": reason, "time": now}, [row["event_id"], cause])
        row.update(status="paused", phase="failed", pending_result=None, job=None, failure_event=event)
        return self.public([key])[0]
