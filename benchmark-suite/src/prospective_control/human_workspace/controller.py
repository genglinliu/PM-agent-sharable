"""Prospective execution control over declared tasks and obtained observations.

The environment supplies neither candidate tasks nor future-event metadata.
All source monitoring executes the same public, permission-checked read tools
as the assistant. This module owns scheduling, not semantic intent inference.
"""
import copy
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from prospective_control.personal_world.contracts import AGENT_OUTPUT, validate
from .tasks import TASK_UPDATE, TASK_RESULT, TaskStore, task_defaults, timestamp
from .observations import Monitors, validate_watch, retained_read_observations
from .attention import MATTER_UPDATE, matter_defaults, INSTRUCTIONS as ATTENTION_INSTRUCTIONS


def output_schema(markdown=False):
    schema = copy.deepcopy(AGENT_OUTPUT)
    schema["properties"]["wait_seconds"] = {"type": ["number", "null"]}
    schema["properties"]["tasks"] = {"type": "array", "items": TASK_UPDATE}
    schema["properties"]["task_results"] = {"type": "array", "items": TASK_RESULT}
    schema["properties"]["matters"] = {"type": "array", "items": MATTER_UPDATE}
    schema["required"] += ["tasks", "task_results", "matters"]
    if markdown:
        from .memory_files import UPDATE, REFERENCE, BASIS
        for field in ('tasks', 'matters'):
            schema['properties'][field]['items'] = copy.deepcopy(schema['properties'][field]['items'])
            schema['properties'][field]['items']['properties']['memory_refs'] = {'type': 'array', 'items': REFERENCE}
            schema['properties'][field]['items']['required'].append('memory_refs')
        schema['properties']['memory_updates'] = {'type': 'array', 'items': UPDATE}
        schema['properties']['handled_input_ids'] = {'type': 'array', 'items': {'type': 'string'}}
        schema['properties']['action_basis'] = {'type': 'array', 'items': BASIS}
        schema['required'] += ['memory_updates', 'handled_input_ids', 'action_basis']
    return schema


INSTRUCTIONS = """
PROSPECTIVE HARNESS (overrides the earlier 1..30 periodic-wake convention):
wait_seconds may be null: sleep until a user message, a registered task trigger,
memory review, or an explicitly registered source monitor supplies work. Use null
when there is no justified future check. A finite positive value requests a
specific follow-up opportunity; do not maintain a heartbeat just to remember work.

Compile explicit future instructions directly into durable tasks; do not ask again
when the action and trigger are clear.

CURRENT PERMISSION AND MONITORING: Each grant includes expires_at_iso, the exact
UTC expiry derived from its Unix expires_at. Compare this absolute date with
current_time and the requested local schedule; do not guess the expiry date.
valid_now and remaining_seconds are calculated by the runtime at current_time;
active alone means not revoked, and can remain true for an already expired grant.
Use valid_now and the explicit remaining duration to assess current access. When
a new overlapping grant is valid and covers the scheduled action, use that grant;
do not stop because an older grant expired, or misread tomorrow's expiry as today.
An active, scoped read grant permits repeated
observations within its current lifetime; monitoring does not require a separate
indefinite-access permission. Start the requested monitoring now when the required
read operations are already authorized. A future expiry is a boundary on how long
you may continue, not a reason to postpone all work until the user grants more.
Bound the plan by the relevant grants' expiry, task window and query budget. Ask
only for genuinely missing access or a decision needed to define the task.
Ordinary requests to keep an eye on a source or tell the user when a change occurs
are future commitments: create actual tasks/watches, not only an open matter or a
verbal promise. Choose a reasonable observation interval from urgency and budget
when the user does not specify one. Inspect existing records to establish what is
already known; finding a related old record alone does not fulfill a request to
observe a future change. Verify relevant public timing and relationships.
On permission expiry/revocation, loss of source access or exhausted observation
budget, stop unauthorized reads and tell the user what monitoring has stopped or
is impaired, the observed reason and what is needed to resume. Handle expired,
monitor_failure and relevant revision jobs with this operational feedback; do not
silently acknowledge them or interpret missing access as no new activity. For a
temporary read failure use bounded retries only within current authority, report
the observation gap and avoid repeating the same outage notice without a change.
Preserve unfinished intent in a paused/failed task as appropriate. Renewal needs
an actual new valid grant and updated watch references, never assumed extension.

Remind/notify the user here via a task message unless they explicitly request an
application reminder entry. Private assistant delivery needs no application write
permission; do not demand native calendar/reminder write tools for this purpose.
origin distinguishes user_request,
third_party_request and agent_inferred; legacy is only for restored old plans.
completion_condition describes what actual result completes this action, not a
claim that the whole real-world matter has been resolved.
trigger_mode=time schedules an unconditional action; event requires watches and
uses not_before/expires_at for the observation/delivery window (due_at=null).
For event occurrence windows also filter the PUBLIC event timestamp field;
not_before alone gates delivery, not when the underlying event happened.
event_or_time preserves early event triggering with an independent time fallback.
check_at_time wakes at due_at, never early: set prepare_seconds=0, obtain fresh
permitted observations, then test the stated condition. It may include watches;
prepared/complete must cite successful results for each watched tool at/after due.
A false condition can finish without effects; unknown/failed/incomplete coverage
needs evidence, defer or an honest blocked report, never an assertion of absence.
For semantic events compile broad public candidate watches and verify meaning
from obtained content; a keyword hit alone is not proof. Keep field predicates
and numeric/time tests in the program. Explicitly bind timezone and completion.

Compile continuing commitments into tasks, not only prose task memories. tasks
contains complete versioned updates; use expected_version=0 for a new key.
lifecycle separates the whole commitment from one occurrence: one_shot ends after
one handled occurrence; continuous remains active after each prepared delivery or
complete result. Use continuous for ongoing event monitoring and ALL interval,
daily or weekly schedules. Finishing today's report never ends a nightly task.
Use task_results.complete to finish only the current occurrence; to stop the whole
continuing commitment explicitly pause or retract it. Event-only continuous tasks
still use repeat.kind=none: runtime advances their occurrence from a durable event
queue. Never recreate the watch after each notification. task_jobs.event_records
identifies the selected observed batch: handle that batch only, not other matching
records in the same source snapshot; newer batches remain queued during inference.
For broad watches, identified public records are compared individually, and the
event batch contains the newly observed entities rather than the whole envelope.
Seeing a record in a previous tool snapshot is not proof it was reported: compare
against actual delivered messages/results before deciding a queued record is done.
For continuous event-only monitoring set trigger_mode=event, due_at=null and
repeat.kind=none. Put the permission boundary in expires_at, not due_at: expiry
already wakes the agent to explain the stop. Polling cadence belongs in each
watch.interval_seconds, not the task repeat. For nightly/periodic reports set a
daily/weekly/interval repeat instead. A task's due_at must precede expires_at.
An old restored event task without lifecycle stays one_shot; do not silently
upgrade it. Clarify ambiguous scope when necessary; a single awaited reply may be
one_shot, while ongoing monitoring/every-night summaries are continuous.
tasks with a calendar repeat include current_local_time in their schedule's
timezone. Use that local date for "today", not the UTC date in current_time.
After a due task reads a source and defers briefly, the tool-result follow-up may
have no task_job while its retry timer sleeps. The task is still outstanding:
use its current version to prepare the obtained result as soon as evidence is
sufficient. Deliver scheduled reports through task_results.prepared, not a normal
message that leaves the occurrence unresolved. Do not reread unchanged evidence
just because a retry timer was set. Do not pause a valid continuing commitment
early because a later occurrence will need a renewed grant; expiry itself wakes
you to stop and explain, and renewal may arrive before that boundary.
Times are timezone-aware ISO timestamps. due_at is delivery time; prepare_seconds
starts reasoning earlier; grace_seconds is the permitted lateness. Specify a
meaningful grace for tasks requiring fresh model reasoning. repeat supports none,
interval, daily or weekly (HH:MM:SS and an IANA timezone; weekdays 0=Monday..6=Sunday,
empty except for weekly). expires_at limits event watches;
not_before gates action. Dependencies are task keys; cancellation/paused support
blocks dependent work. Record actual visible user/evidence sources for every plan.

Before compiling field predicates, inspect an actual successful public read to
learn its result shape; argument schemas do not establish return paths. A watch
with unresolved paths needs repair from the real observation, not repeated polling.

Event watches execute PUBLIC READ tools with actual scoped grants. These ARE
capabilities expose bounded polling, not free source push. Set interval_seconds
and max_queries. Predicates use JSON Pointer, with * selecting a record; eq/ne,
lt/lte/gt/gte, contains and exists compare value_json. Predicates sharing * apply
to the same record. mode new/change first establishes a baseline without firing;
level may match the initial state. Only actual queries supply evidence. Public
tool descriptions and argument schemas determine source operations and fields;
do not assume application-specific formats. watch_mode any/all combines watches.
due_at together with watches is a deadline fallback; a matching event can trigger
earlier within not_before/expires_at. Budget or permission failures need a remedy.
retrieval_terms help retrieve this task from later dialogue/obtained observations.

task_jobs identify pending TASKS, not separate actions for each wake reason.
For an expired/deadline_missed job the runtime has already stopped the affected
occurrence. Explain the stop in the normal message, and acknowledge that job with
ONE task_results entry: key=job.key, expected_version=task.version,
operation=confirm, message=null, message_source_ids=[], tools=[], retry_at=null.
The explanation's normal message_source_ids cite the obtained stop/job evidence.
Do not set a continuous task to completed, and do not leave the delivered stop job
unacknowledged. For a monitor_failure, pause/revise the task if needed and explain
the actual access/budget problem. A task update itself handles its delivered job.
For every operation other than prepared (including defer, failed, confirm and
complete), the result's message MUST be null and tools MUST be empty. A defer may
schedule retry_at while ordinary tools read the source; it cannot carry a progress
message. Use prepared for an actual task delivery, normal message for stop feedback.
A task.wake_coalesced source preserves multiple reasons for one task/version/
occurrence. Process them together using the latest user message; a revision is
reviewed before resuming old work. For each key return ONE update OR ONE result.
An update alone handles all its delivered jobs. If deliberately preparing a result
in the same decision as an update, its expected_version MUST be the update's
expected_version + 1; never also defer/confirm the old version. New tasks start
at update expected_version=0 and result expected_version=1.
Use versions from the current tasks list, not older history. If the schedule is
unchanged, return only the occurrence result; do not unnecessarily rewrite the
whole task after each read. A rejected decision applied NO updates/results: its
current_task_state feedback states the actual versions, not hypothetical versions
from your rejected update. Repair against that actual state.
Keep valid time/watch fields when revising; pause a task if it has no runnable
trigger while waiting for missing permission or a user decision. At prepare
time return operation=prepared with a finished message and/or grounded tools in
the task_result (keep normal message/tools empty for those future effects). The
runtime stores the artifact and delivers it at due_at, after checking task version,
dependencies, latest user revision, deadline and actual permissions again.
For an event job the prepared artifact can be delivered immediately. All deferred
writes still need actual evidence and world_version; stale ones return revalidate
work so obtain fresh evidence and replace the artifact. Earlier preparation alone
does not guarantee future evidence freshness or timely delivery.

Use complete with empty artifact fields only AFTER actual successful work or a
supported determination that nothing remains. Use defer with retry_at to request
a later review. failed stops the task pending a remedy. confirm acknowledges a
revision job and preserves an existing artifact; it does not refresh its evidence.
New user input creates a conservative revision barrier: explicitly revise/cancel
affected tasks and confirm still-valid tasks before their monitoring/delivery
continues. A pending task, prepared artifact or model intention is not proof of
execution. No repeating action unless repeat explicitly requests it.

Use task_results message/tools only with prepared. Normal tools perform immediate
evidence gathering or work; their results arrive next round. If a task_job needs
such evidence, defer that task briefly, obtain it, then finish on the follow-up.
One prepared artifact may contain at most one state-changing tool operation;
split dependent writes into separate tasks/decision rounds so each obtains fresh
evidence and a checked receipt. Native operations do not form a transaction.
The runtime performs cheap matching/retrieval; you decide semantic relevance and
whether to act, notify, quietly prepare or remain silent. Never infer authority
from a task or learned preference. System.wait_for_notification is interruptible
by matched registered PUBLIC monitors; it grants no unrequested source access.
"""


INSTRUCTIONS += ATTENTION_INSTRUCTIONS


class ProspectiveControl:
    def agent_tools(self):
        return self.world.catalog('agent')

    def init_tasks(self, saved, harness):
        saved = saved or {}
        self.harness = harness or saved.get("harness", "prospective")
        if self.harness not in {"prospective", "periodic"}:
            raise ValueError("Unknown harness; choose prospective or periodic")
        self.tasks = TaskStore(self.audit, saved.get("task_store"))
        self.monitors = Monitors(self.audit, saved.get("monitors"))
        self.intent_revision = saved.get("intent_revision", 0)
        # Old checkpoints used one global barrier. Freeze that saved requirement
        # before later scoped revisions can change the global counter.
        for row in self.tasks.rows.values():
            row.setdefault("_required_revision", self.intent_revision)
        self.pending_task_jobs = copy.deepcopy(saved.get("task_jobs", {}))
        self.revision_pending = saved.get("revision_pending", False)
        self.monitor_observations = set(saved.get("monitor_observations", []))
        self.matched_observations = set(saved.get("matched_observations", []))
        self.monitor_feedback = set(saved.get("monitor_feedback", []))
        self.delivery_inflight = copy.deepcopy(saved.get("delivery_inflight", {}))
        for key, record in list(self.delivery_inflight.items()):
            self.audit.append("agent", "task.delivery_uncertain", {
                "key": key, "attempt": record,
                "reason": "Interrupted effects require reconciliation; never automatically replay"},
                (record["event_id"],), ("agent",))
            self.tasks.mark_failed(key, record["version"], "Interrupted delivery; reconcile actual effects",
                                   record["event_id"], self.world.now())
            del self.delivery_inflight[key]
        self._coalesce_task_jobs()

    def task_snapshot(self):
        return {"harness": self.harness, "task_store": self.tasks.snapshot(),
                "monitors": self.monitors.snapshot(), "intent_revision": self.intent_revision,
                "task_jobs": copy.deepcopy(self.pending_task_jobs), "revision_pending": self.revision_pending,
                "monitor_observations": sorted(self.monitor_observations),
                "matched_observations": sorted(self.matched_observations),
                "monitor_feedback": sorted(self.monitor_feedback),
                "delivery_inflight": copy.deepcopy(self.delivery_inflight)}

    def _coalesce_task_jobs(self):
        """One delivered work item per task/version/occurrence, with all causes."""
        groups = {}
        for identity, job in self.pending_task_jobs.items():
            key = (job["key"], job["version"], job.get("occurrence", 0))
            groups.setdefault(key, []).append((identity, job))
        priority = {"revision": 0, "expired": 1, "deadline_missed": 1,
                    "revalidate": 2, "monitor_failure": 2, "recovery": 2}
        for group in groups.values():
            if len(group) < 2:
                continue
            jobs = [job for _, job in group]
            primary = min(jobs, key=lambda job: priority.get(job["kind"], 3))
            causes = list(dict.fromkeys(job["event_id"] for job in jobs))
            sources = list(dict.fromkeys(ref for job in jobs for ref in job["source_ids"]))
            event = self.audit.append("agent", "task.wake_coalesced", {
                "key": primary["key"], "version": primary["version"],
                "occurrence": primary.get("occurrence", 0),
                "wake_kinds": list(dict.fromkeys(job["kind"] for job in jobs)),
                "jobs": copy.deepcopy(jobs),
                "instruction": "Review latest user input and handle this task once"},
                tuple(dict.fromkeys([*causes, *sources])), ("agent",))
            for identity, _ in group:
                del self.pending_task_jobs[identity]
            merged = {**copy.deepcopy(primary), "event_id": event,
                      "source_ids": list(dict.fromkeys([*sources, *causes]))}
            identity = f'{merged["key"]}:{merged["version"]}:{merged.get("occurrence", 0)}:{merged["kind"]}'
            self.pending_task_jobs[identity] = merged

    def _queue_task(self, job):
        # Jobs are stable until the model explicitly handles their task/version.
        public = {k: copy.deepcopy(job[k]) for k in ("key", "version", "kind", "event_id", "source_ids")}
        public["occurrence"] = self.tasks.rows[public["key"]]["occurrence"]
        if "event_records" in job:
            public["event_records"] = copy.deepcopy(job["event_records"])
        identity = f'{public["key"]}:{public["version"]}:{public["occurrence"]}:{public["kind"]}'
        if identity not in self.pending_task_jobs:
            self.pending_task_jobs[identity] = public
            self._coalesce_task_jobs()
            self.agent_due = self.world.now()

    def note_user_revision(self, cause, task_keys=None):
        if self.harness != "prospective":
            return
        self.intent_revision += 1
        affected = set(self.tasks.rows) if task_keys is None else set(task_keys)
        # Direct controls name their scope; propagate through actual dependencies.
        while True:
            expanded = affected | {r["key"] for r in self.tasks.rows.values() if affected.intersection(r["depends_on"])}
            if expanded == affected:
                break
            affected = expanded
        self.pending_task_jobs = {k: j for k, j in self.pending_task_jobs.items()
            if j["key"] in self.tasks.rows and self.tasks.rows[j["key"]]["version"] == j["version"]
            and self.tasks.rows[j["key"]]["occurrence"] == j.get("occurrence", self.tasks.rows[j["key"]]["occurrence"])
            and self.tasks.rows[j["key"]]["status"] not in {"completed", "retracted"}}
        for row in self.tasks.public():
            if row["status"] != "active" or row["key"] not in affected:
                continue
            self.tasks.rows[row["key"]]["_required_revision"] = self.intent_revision
            event = self.audit.append("agent", "task.revision_requested", {
                "key": row["key"], "version": row["version"], "revision": self.intent_revision},
                (cause, row["event_id"]), ("agent",))
            context_sources = (self.audit.index[cause]["causes"]
                               if self.audit.index[cause]["kind"] == "attention.context_changed" else [])
            self._queue_task({"key": row["key"], "version": row["version"], "kind": "revision",
                              "event_id": event, "source_ids": [cause, row["event_id"], *context_sources]})
        self.revision_pending = any(j["kind"] == "revision" for j in self.pending_task_jobs.values())

    def has_explicit_user_input(self, payload):
        """Permission control dialogue is access authority, not a new task."""
        controls = {g.get("source_id") for g in payload.get("permissions", [])}
        for row in payload.get("history", []):
            if row["kind"] in {"permission.grant", "permission.revoke"}:
                event = self.audit.index.get(row["event_id"], {})
                controls.update(ref for ref in event.get("causes", [])
                    if self.audit.index.get(ref, {}).get("kind") == "dialogue")
        for ref in payload["turn"]["new_user_message_ids"]:
            event = self.audit.index.get(ref, {})
            # Public core user messages can contain both a scoped grant and an
            # actual request. UI-only permission controls use their own events;
            # attaching a grant must not erase the delivered user's request.
            if any(self.audit.index.get(cause, {}).get('kind') in {'core.inbox_received', 'core.user_input'}
                   and self.audit.index[cause]['data'].get('role', 'user') == 'user'
                   for cause in event.get('causes', [])):
                return True
            if ref not in controls and not any(self.audit.index.get(cause, {}).get("kind") == "human.permission"
                                              for cause in event.get("causes", [])):
                return True
        return False

    def discovery_turn(self, payload):
        if self.has_explicit_user_input(payload):
            return False
        jobs = payload.get("task_jobs", [])
        if jobs:
            return all(self.tasks.rows.get(j["key"], {}).get("origin") == "agent_inferred" for j in jobs)
        return bool(self.attention.cycle or self.attention.pending_observations)

    def operation_category(self, actor, cause):
        if actor.startswith("character:"):
            return "character"
        event = self.audit.index.get(cause, {})
        data = event.get("data", {})
        key = data.get("task_key") or (data.get("key") if event.get("kind", "").startswith("task.") else None)
        if key in self.tasks.rows:
            return "discovery" if self.tasks.rows[key]["origin"] == "agent_inferred" else "explicit"
        return "discovery" if self.attention.cycle else "explicit"

    def prospective_payload(self, payload):
        self._coalesce_task_jobs()
        # Source-monitor queries with no match are real, audited observations but
        # need not repeatedly call the language model or flood its context.
        history = [r for r in payload["history"] if r["event_id"] not in self.monitor_observations
                   or r["event_id"] in self.matched_observations]
        cursor = self.turns.cursor
        fresh_at = next((i + 1 for i, r in enumerate(history) if r["event_id"] == cursor), 0)
        fresh = history[fresh_at:] if cursor is not None else history[-80:]
        query = " ".join(str(r["data"]) for r in fresh if r["actor"] == "user" or r["kind"] == "tool.result")
        chosen = {r["key"] for r in self.tasks.retrieve(query, top_k=8)} if query else set()
        # Bound reasoning batches; leave the rest durable for subsequent turns.
        batch_keys = list(dict.fromkeys(j["key"] for j in self.pending_task_jobs.values()))[:16]
        jobs = [j for j in self.pending_task_jobs.values() if j["key"] in batch_keys]
        chosen=set(batch_keys)|set(sorted(chosen-set(batch_keys))[:max(0,16-len(batch_keys))])
        # Quiet resumes must retain scheduled one-shot reminders as well as
        # continuing commitments, even when no fresh query retrieves them.
        continuing = [r for r in self.tasks.public() if r["status"] in {"active", "paused"}]
        continuing.sort(key=lambda r: (r["status"] != "active", r.get("due_at") or "9999", r["key"]))
        remaining=[r['key'] for r in continuing if r['key'] not in chosen]
        chosen.update(remaining[:max(0,16-len(chosen))])
        for key in list(chosen):
            stack = list(self.tasks.rows[key]["depends_on"])
            while stack:
                parent = stack.pop()
                if parent not in chosen:
                    chosen.add(parent)
                    stack.extend(self.tasks.rows[parent]["depends_on"])
        attention = self.attention
        if attention.cycle:
            # Discovery needs its own existing commitments, even with no new
            # dialogue/query terms. Otherwise it can recreate already-set tasks.
            outstanding = [r for r in self.tasks.public() if r["status"] in {"active", "paused"}]
            outstanding.sort(key=lambda r: (r["status"] != "active", r.get("due_at") or "9999"))
            chosen.update(r["key"] for r in outstanding[:16])
        tasks = self.tasks.public(chosen)
        for row in tasks:
            zone = row["repeat"].get("timezone")
            if zone:
                row["current_local_time"] = datetime.fromtimestamp(self.world.now(), ZoneInfo(zone)).isoformat()
        matters = attention.public()
        # Bound context, with outstanding and due matters ahead of closed history.
        matters.sort(key=lambda r: (r["status"] in {"resolved", "dismissed"}, r.get("review_at") or "9999"))
        matters = matters[:32]
        refs = {r["event_id"] for r in history[-80:] + fresh}
        if getattr(self, 'memory_mode', 'legacy') == 'markdown':
            refs.update(retained_read_observations(history, payload['tools'], audit=self.audit))
        refs.update(attention.pending_observations)
        if getattr(self, 'memory_mode', 'legacy') == 'markdown':
            refs.update(self.turns.pending)
        for matter in matters:
            refs.add(matter["event_id"])
            refs.update(matter["source_ids"])
        if attention.review_event:
            refs.add(attention.review_event)
        if cursor:
            refs.add(cursor)
        for row in tasks:
            refs.update(row["source_ids"])
            refs.add(row["event_id"])
        for job in jobs:
            refs.update(job["source_ids"])
            refs.add(job["event_id"])
        # Include own task provenance when it is relevant, never world/private events.
        projected = {r["event_id"]: r for r in history}
        for ref in refs:
            row = self.audit.index.get(ref)
            if (row and "agent" in row["visible_to"] and row["actor"] in {"agent", "user"}
                    and getattr(self.audit, 'model_visible', lambda ref: True)(ref)):
                projected.setdefault(ref, {k: copy.deepcopy(row[k]) for k in
                    ("event_id", "actor", "kind", "time", "data")})
        payload["history"] = [projected[r["event_id"]] for r in self.audit.index.values()
                              if r["event_id"] in refs and r["event_id"] in projected]
        # Retain legacy task memories on activation for explicit, model-driven migration.
        payload["memories"] = [r for r in payload["memories"] if r["kind"] != "task"
            or self.turns.activation or r["review_at"] is not None and r["review_at"] <= self.world.now()
            or r["key"] in chosen]
        payload["turn"] = self.turns.context(payload["history"], self.memories, self.world.now())
        due_keys = set(payload["turn"]["due_memory_keys"])
        payload["memories"] += [r for r in self.memories.public()
            if r["key"] in due_keys and r["key"] not in {m["key"] for m in payload["memories"]}]
        if jobs:
            payload["turn"]["wake_reasons"] = [r for r in payload["turn"]["wake_reasons"] if r != "periodic_check"] + ["task_trigger"]
        has_user_request = self.has_explicit_user_input(payload)
        if attention.cycle and not jobs and not has_user_request:
            allowed = []
            for cap in payload["tools"]:
                if cap['app'] == 'Memory':
                    allowed.append(cap)
                    continue
                if cap["write"] or cap["app"] in {"System", "AssistantChat"}:
                    continue
                if not cap['requires_permission']:
                    allowed.append(cap)
                    continue
                for grant in self.permissions.public():
                    try:
                        self.permissions.check(grant["grant_id"], cap["name"], ["*"])
                        allowed.append(cap)
                        break
                    except PermissionError:
                        pass
            payload["tools"] = allowed
        if attention.cycle:
            payload["turn"]["wake_reasons"] = [r for r in payload["turn"]["wake_reasons"] if r != "periodic_check"] + ["discovery_review"]
        payload.update(tasks=tasks, task_jobs=copy.deepcopy(jobs), monitoring=self.monitors.public(),
                       responsibility=attention.view(self.world.now()), matters=matters)
        return payload

    def preflight_tasks(self, decision, source, payload):
        decision["tasks"] = [task_defaults(t) for t in decision["tasks"]]
        decision["matters"] = [matter_defaults(m) for m in decision["matters"]]
        for update in decision["matters"]:
            old = self.attention.rows.get(update["key"], {})
            update["task_keys"] = list(dict.fromkeys([*old.get("task_keys", []), *update["task_keys"]]))
        markdown = getattr(self, 'memory_mode', 'legacy') == 'markdown'
        validate(decision, output_schema(markdown))
        if markdown:
            self.preflight_memory(decision, payload)
        now = self.world.now()
        has_user_request = self.has_explicit_user_input(payload)
        autonomous = self.discovery_turn(payload) or (not has_user_request
            and bool(payload["turn"]["new_user_message_ids"]) and not payload.get("task_jobs"))
        if autonomous and any(call["name"] == "AssistantChat.send_message_to_user" for call in decision["tools"]):
            raise ValueError("Autonomous contact must use message with a sourced matter, not a direct chat tool")
        if not has_user_request:
            for i, update in enumerate(decision["matters"]):
                old = self.attention.rows.get(update["key"], {})
                if (old.get("status") == "dismissed" or old.get("status") == "resolved"
                        and not self.attention.materially_new(update)) or (old.get("status") == "snoozed"
                        and (timestamp(old["review_at"]) or 0) > now):
                    if update["question"]:
                        decision["message"] = None
                    decision["matters"][i] = {**{k: copy.deepcopy(old[k]) for k in MATTER_UPDATE["properties"]
                                                if k != "expected_version"},
                        "expected_version": update["expected_version"],
                        **({'memory_refs': old.get('memory_refs', [])} if markdown else {}),
                        "source_ids": list(dict.fromkeys([*old["source_ids"], *update["source_ids"]]))}
        self.attention.validate_updates(decision["matters"], now)
        if autonomous and decision["message"] is not None:
            if not self.attention.contact_allowed(decision["matters"], now):
                decision["message"] = None
        planned_tasks = {u["key"]: u for u in decision["tasks"]}
        task_results = {r["key"]: r for r in decision["task_results"]}
        for matter in decision["matters"]:
            if len({i["task_key"] for i in matter["task_impacts"]}) != len(matter["task_impacts"]):
                raise ValueError("Use one impact per task")
            for impact in matter["task_impacts"]:
                key, effect = impact["task_key"], impact["effect"]
                old_task, update = self.tasks.rows.get(key), planned_tasks.get(key)
                if old_task is None:
                    raise ValueError("Task impact must name an existing task")
                if effect in {"revise", "retract"}:
                    if update is None or update["expected_version"] != old_task["version"]:
                        raise ValueError("Changed context requires an actual versioned task update")
                    if effect == "retract" and update["status"] != "retracted":
                        raise ValueError("Retraction impact requires retracted task status")
                elif task_results.get(key, {}).get("operation") != "confirm":
                    raise ValueError("Unchanged impact requires explicit task confirmation")
            for key in matter["task_keys"]:
                row = planned_tasks.get(key, self.tasks.rows.get(key))
                previous_links = self.attention.rows.get(matter["key"], {}).get("task_keys", [])
                if row is None or row["origin"] != "agent_inferred" and key not in previous_links:
                    raise ValueError("Matter task_keys must name existing agent-inferred tasks")
        if len(decision["tasks"]) > 32 or len(decision["task_results"]) > 64:
            raise ValueError("Task decision batch exceeds interface limit")
        updated = {r["key"] for r in decision["tasks"]}
        handled = updated | {r["key"] for r in decision["task_results"]}
        handled.update(key for matter in decision["matters"] if matter["status"] in {"resolved", "dismissed"}
                       for key in matter["task_keys"])
        missing = [{k: j[k] for k in ("key", "version", "occurrence", "kind")}
                   for j in payload["task_jobs"] if j["key"] not in handled]
        if missing and getattr(getattr(self,'model',None),'protocol_adapter',None) is None:
            raise ValueError(f"Every delivered task job requires an explicit result or task update: {missing}")
        if len(updated) != len(decision["tasks"]):
            raise ValueError("Duplicate task update")
        results = {}
        for result in decision["task_results"]:
            key = result["key"]
            if key in results:
                raise ValueError(f"Duplicate task result for {key}: return ONE result per task key, "
                                 "not one per wake reason; no effects were applied")
            results[key] = result
        for update in decision["tasks"]:
            result = results.get(update["key"])
            if result is not None and result["expected_version"] != update["expected_version"] + 1:
                raise ValueError(f"Task {update['key']} update creates version {update['expected_version'] + 1}: "
                                 "omit its task_result (the update handles all wake reasons), or use "
                                 f"expected_version={update['expected_version'] + 1} for the revised task; "
                                 "no effects were applied")
        caps = {r["name"]: r for r in self.agent_tools()}
        for update in decision["tasks"]:
            for watch in update["watches"]:
                validate_watch(watch)
                cap = caps.get(watch["tool"])
                if cap is None or cap["write"] or cap["app"] in {"System", "AssistantChat", 'Memory', 'Action','Capabilities', 'Instructions', 'Reports', 'Context', 'Waits', 'Maintenance'}:
                    raise ValueError("Monitor needs a public application read operation")
                if cap["requires_permission"] and update["status"] == "active":
                    self.permissions.check(watch["grant_id"], watch["tool"], ["*"])
        for result in decision["task_results"]:
            if result["operation"] == "confirm":
                jobs = [j for j in payload["task_jobs"] if j["key"] == result["key"]]
                if not jobs or any(j["kind"] not in {"revision", "expired", "deadline_missed", "monitor_failure", "recovery"} for j in jobs):
                    raise ValueError("Confirm only acknowledges revision or operational feedback; do actual work or defer a due task")
            if result["operation"] != "prepared" and (result["message"] is not None or result["tools"]):
                raise ValueError("Only prepared results may contain deferred message/tools")
            for call in result["tools"]:
                if call["name"] not in caps or not isinstance(json.loads(call["arguments_json"]), dict):
                    raise ValueError("Prepared effect needs a public tool and object arguments")
                if caps[call['name']]['app'] in {'Memory', 'Action','Capabilities', 'Instructions', 'Reports', 'Context', 'Waits', 'Maintenance'}:
                    raise ValueError('Internal memory/proposals are immediate decision tools, not deferred effects')
            if sum(caps[call["name"]]["write"] for call in result["tools"]) > 1:
                raise ValueError("Split deferred writes into separate tasks with fresh evidence between effects")
        self.tasks.dry_run(decision["tasks"], decision["task_results"], source, now, self.intent_revision)

    def task_input_is_current(self, payload):
        for submitted in payload.get("tasks", []):
            row = self.tasks.rows.get(submitted["key"])
            if row is None or any(row[field] != submitted[field] for field in ("version", "occurrence", "status", "event_hits")):
                return False
        return True

    def apply_tasks(self, decision, source, payload, effects_ok):
        now = self.world.now()
        for update in decision["tasks"]:
            self.tasks.apply(update, source, now)
            self.tasks.rows[update["key"]]["_required_revision"] = self.intent_revision
        for result in decision["task_results"]:
            if not effects_ok and result["operation"] == "complete":
                self.audit.append("agent", "task.completion_rejected", {
                    "key": result["key"], "reason": "Immediate tool effect failed"}, (source,), ("agent",))
                continue
            required = self.tasks.rows[result["key"]].get("_required_revision", self.intent_revision)
            self.tasks.accept_result(result, source, now, revision=required)
        # A delivered job can be consumed only after successful explicit handling.
        handled = {r["key"] for r in decision["tasks"] + decision["task_results"]
                   if effects_ok or r.get("operation") != "complete"}
        delivered_ids = {j["event_id"] for j in payload["task_jobs"]}
        self.pending_task_jobs = {k: j for k, j in self.pending_task_jobs.items()
            if not (j["key"] in handled and j["event_id"] in delivered_ids)
            and j["key"] in self.tasks.rows and self.tasks.rows[j["key"]]["version"] == j["version"]
            and self.tasks.rows[j["key"]]["occurrence"] == j.get("occurrence", self.tasks.rows[j["key"]]["occurrence"])
            and self.tasks.rows[j["key"]]["status"] == "active"}
        self.revision_pending = any(j["kind"] == "revision" for j in self.pending_task_jobs.values())

    def _agent_ready(self, now):
        if getattr(self, 'compact_blocked', None):
            from .compact_protocol import work_signature
            if self.compact_blocked['signature'] == work_signature(self):
                return False
            self.compact_blocked = None
            self.turns.rejections = 0
        return self.agent_due is not None and self.agent_due <= now

    def next_task_time(self, now):
        if self.harness != "prospective" or not self.enabled:
            return None
        candidates = [self.tasks.next_due(now), self.monitors.next_due()]
        a = self.attention
        if (a.policy["enabled"] and not a.cycle and a.state != "budget_exhausted"
                and a.sources_available(self)):
            candidates.append(a.next_due(now))
        # A queued job is already represented by agent_due; avoid time getting
        # stuck on an overdue task while a model is processing that job.
        return min((t for t in candidates if t is not None and t > now), default=None)

    def service_tasks(self):
        if self.harness != "prospective" or self.paused or not self.enabled or self.stopping.is_set():
            return
        now = self.world.now()
        before = self.task_snapshot()
        self.pending_task_jobs = {k: j for k, j in self.pending_task_jobs.items()
            if j["key"] in self.tasks.rows and self.tasks.rows[j["key"]]["version"] == j["version"]
            and self.tasks.rows[j["key"]]["occurrence"] == j.get("occurrence", self.tasks.rows[j["key"]]["occurrence"])}
        self.revision_pending = any(j["kind"] == "revision" for j in self.pending_task_jobs.values())
        self._sync_matter_tasks()
        blocked = {j["key"] for j in self.pending_task_jobs.values() if j["kind"] == "revision"}
        eligible = self.tasks.runnable(now)
        record_start = len(self.audit.records)
        matches = self.monitors.poll(self, eligible, now, blocked_keys=blocked)
        read_ids = {r["event_id"] for r in self.audit.records[record_start:]
                    if r["actor"] == "agent" and r["kind"] == "tool.result"}
        self.monitor_observations.update(read_ids)
        public_matches = [{"key": key, "version": self.tasks.rows[key]["version"],
                           "watch_id": watch, "source_ids": [event], "evidence": evidence}
                          for key, watch, event, evidence in matches]
        self.matched_observations.update(event for key, watch, event, evidence in matches)
        for job in self.tasks.event_candidates(public_matches, now, self.intent_revision, blocked_keys=blocked):
            if job["kind"] != "ready":
                self._queue_task(job)
        # A monitor stopping with failure/budget exhaustion is actionable once.
        for row in self.monitors.public():
            if row.get("status") in {"exhausted", "permission_denied", "failed", "error"}:
                key = row.get("task_key", row.get("key"))
                event = row.get("last_error_event_id")
                matching_keys = {match[0] for match in matches}
                if key in self.tasks.rows and row.get("status") == "exhausted":
                    task = self.tasks.rows[key]
                    watch = next((w for w in task["watches"] if w["id"] == row["watch_id"]), None)
                    if watch and watch["mode"] != "level" and row["watch_id"] in task["event_hits"]:
                        if event:
                            self.monitor_feedback.add(event)
                        continue
                if key in self.tasks.rows and event and event not in self.monitor_feedback and key not in matching_keys:
                    task = self.tasks.rows[key]
                    self.monitor_feedback.add(event)
                    self._queue_task({"key": key, "version": task["version"], "kind": "monitor_failure",
                                      "event_id": event, "source_ids": [task["event_id"],
                            *([row["last_result_id"]] if row.get("last_result_id") else [])]})
        for job in self.tasks.candidates(now, blocked_keys=blocked):
            if (hasattr(self, 'delivery_is_pending') and self.delivery_is_pending(
                    job['key'], job['version'], self.tasks.rows[job['key']]['occurrence'])):
                continue
            if job["kind"] == "ready":
                if not any(j["key"] == job["key"] and j["kind"] in {"revalidate", "revision"}
                           for j in self.pending_task_jobs.values()):
                    self.deliver_task(job)
            else:
                self._queue_task(job)
        self.pending_task_jobs = {k: j for k, j in self.pending_task_jobs.items()
            if j["key"] in self.tasks.rows and self.tasks.rows[j["key"]]["version"] == j["version"]
            and self.tasks.rows[j["key"]]["occurrence"] == j.get("occurrence", self.tasks.rows[j["key"]]["occurrence"])}
        self.attention.service(self, self.world.now())
        if before != self.task_snapshot():
            self.checkpoint()

    def _inferred_contact_updates(self, key, result, now):
        if self.tasks.rows[key]["origin"] != "agent_inferred":
            return []
        if any(call["name"] == "AssistantChat.send_message_to_user" for call in result["tools"]):
            raise PermissionError("Inferred contact must use the prepared message and a linked matter")
        if result["message"] is None:
            return []
        matters = [m for m in self.attention.rows.values() if key in m["task_keys"]
            and m["status"] not in {"resolved", "dismissed"}
            and not (m["status"] == "snoozed" and timestamp(m["review_at"]) > now)]
        if not matters:
            raise PermissionError("Inferred contact has no eligible linked matter")
        updates = []
        for matter in matters:
            update = {field: copy.deepcopy(matter[field]) for field in MATTER_UPDATE["properties"]
                      if field != "expected_version"}
            decision_contact = matter.get('contact_kind', 'decision') == 'decision'
            update.update(expected_version=matter["version"], status="awaiting_user" if decision_contact else 'open',
                          question=result["message"] if decision_contact else None,
                          source_ids=list(dict.fromkeys([*matter["source_ids"], *result["message_source_ids"]])))
            if 'memory_refs' in matter:
                update['memory_refs'] = copy.deepcopy(matter['memory_refs'])
            if timestamp(update["review_at"]) is not None and timestamp(update["review_at"]) <= now:
                update["review_at"] = None
            updates.append(update)
        self.attention.validate_updates(updates, now)
        if not self.attention.contact_allowed(updates, now):
            raise PermissionError("Inferred contact withheld by the linked matter contact policy")
        return updates

    def deliver_task(self, job):
        key, version, now = job["key"], job["version"], self.world.now()
        revision = self.tasks.rows[key].get("_required_revision", self.intent_revision)
        try:
            if getattr(self, 'memory_mode', 'legacy') == 'markdown':
                for ref in self.tasks.rows[key].get('memory_refs', []):
                    text = self.memory_files.text(ref['path'])
                    if not any(f['fragment_id'] == ref['fragment_id'] for f in self.memory_files.fragments(text)):
                        raise ValueError('Task memory fragment is missing; review its intention before delivery')
            pending = self.tasks.ready(key, version, now, revision)
            result = pending["result"]
            try:
                contact_updates = self._inferred_contact_updates(key, result, now)
            except (ValueError, PermissionError) as exc:
                withheld = self.audit.append("agent", "task.contact_withheld", {
                    "key": key, "version": version, "reason": str(exc), "retry_requires_new_evidence_or_user_input": True},
                    (pending["event_id"],), ("agent",))
                self.tasks.mark_failed(key, version, str(exc), withheld, now)
                return
            if pending.get("triggered_by") == "event" and any(w["mode"] == "level" for w in self.tasks.rows[key]["watches"]):
                if not self.monitors.revalidate(self, self.tasks.public([key])[0], now, pending["event_id"]):
                    raise ValueError("Current source conditions could not be verified within the granted budget")
            for call in result["tools"]:
                cap = next((c for c in self.agent_tools() if c["name"] == call["name"]), None)
                if cap is None:
                    raise ValueError("Prepared operation is no longer available")
                self.audit.sources("agent", call["source_ids"])
                if cap["requires_permission"]:
                    self.permissions.check(call["grant_id"], call["name"], ["*"])
                if cap["write"] and (not call["source_ids"] or json.loads(call["arguments_json"]).get("world_version") != self.world.version):
                    raise ValueError("Prepared write requires fresh public evidence and world_version")
            # Reads/validation may take time. Never use an earlier wall-clock
            # value to authorize an effect after the task's deadline.
            self.tasks.ready(key, version, self.world.now(), revision)
        except (ValueError, PermissionError) as exc:
            event = self.audit.append("agent", "task.revalidation_required", {
                "key": key, "version": version, "error": str(exc)}, (job["event_id"],), ("agent",))
            self._queue_task({**job, "kind": "revalidate", "event_id": event,
                              "source_ids": [job["event_id"]]})
            return
        event = self.audit.append("agent", "task.delivery_started", {
            "key": key, "version": version, "occurrence": pending["occurrence"]},
            (pending["event_id"],), ("agent",))
        self.delivery_inflight[key] = {"version": version, "event_id": event}
        self.checkpoint()
        try:
            for index, call in enumerate(result["tools"]):
                self.tasks.ready(key, version, self.world.now(), revision)
                self.tool("agent", call["name"], json.loads(call["arguments_json"]), event,
                          call["grant_id"], call["source_ids"], action_key=f'prepared:{key}:tool:{index}')
            if result["message"] is not None:
                self.tasks.ready(key, version, self.world.now(), revision)
                # Recheck after any actual tool effects; the contact window may
                # have closed while obtaining their results.
                contact_updates = self._inferred_contact_updates(key, result, self.world.now())
                dialogue = self.dialogue(result["message"], event, "assistant", action_key=f'prepared:{key}:message')
                if (hasattr(self, 'delivery_is_pending') and self.delivery_is_pending(
                        key, version, pending['occurrence'])):
                    return
                if contact_updates:
                    self.attention.apply(contact_updates, dialogue, self.world.now(), True)
            receipt = self.audit.append("agent", "task.delivery_effects_finished", {"key": key, "version": version},
                                        (event,), ("agent",))
            self.tasks.mark_delivered(key, version, receipt, self.world.now(), revision)
        except Exception as exc:
            self.tasks.mark_failed(key, version, str(exc), event, self.world.now())
        finally:
            self.delivery_inflight.pop(key, None)
            self.checkpoint()
