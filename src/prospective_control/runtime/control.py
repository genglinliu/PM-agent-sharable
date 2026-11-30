"""Shared validated agent control; environment hosts supply I/O and scheduling."""
import copy
import json
from datetime import datetime, timezone

from prospective_control.personal_world.contracts import (context, validate_decision_sources,
    validate_decision_controls, validate)
from prospective_control.personal_world.model import Model, AGENT_INSTRUCTIONS
from prospective_control.human_workspace.markdown_control import MarkdownControl
from prospective_control.human_workspace.controller import ProspectiveControl, INSTRUCTIONS as TASK_INSTRUCTIONS, output_schema
from prospective_control.human_workspace.resources import request_token_reserve
from prospective_control.human_workspace.language import response_language, INSTRUCTIONS as LANGUAGE_INSTRUCTIONS

HUMAN_INSTRUCTIONS = AGENT_INSTRUCTIONS + """
The user is a human using these applications. Tool argument schemas are public
capabilities. Tools marked requires_permission=false need no grant. Other tools
require a scoped unexpired grant. This gateway's targets are application-wide '*';
permission remains limited to the exact listed operations. Use current tool result
world_version for writes. Do not access world editing or character configuration.
AssistantChat tools are the same human conversation as message; avoid sending the
same text twice. No other participant has access to your private memory.

turn describes this decision opportunity using only delivered inputs. Its
new_user_message_ids are messages delivered since your last applied decision;
older user messages remain history, not repeated requests. last_observed_event_id
tracks delivery, NOT task completion. Continue unfinished work using task memory
and actual results; persist future reviews for continuing commitments.

Answer an ordinary one-time question once. After reporting its result, it is
finished unless the user asks again or explicitly requests ongoing updates.
Activation, a periodic wake, clock advancement and a successful null wait result
do not create another user question or an implied request to speak. Previous
assistant repetitions are history, not a standing instruction. With no new user
input, you may inspect relevant permitted sources or review due work; send a
message only for a useful new finding, a necessary question, or a due requested
report. Otherwise return message=null. A new observation need not be announced.
Respect completed/paused/retracted tasks. If runtime_feedback rejects a decision,
repair it using IDs actually present in this input; rejected effects did not run.
""" + LANGUAGE_INSTRUCTIONS


class AgentControl(MarkdownControl, ProspectiveControl):
    def payload(self):
        history = self.audit.history("agent")
        # Human sessions retain the delivered conversation and referenced sources.
        # No world snapshot, character background or future queue is included.
        now = self.world.now()
        payload = context("agent", datetime.fromtimestamp(now, timezone.utc).isoformat(),
            self.agent_tools(), history, self.memories.public(), self.permissions.public())
        for grant in payload["permissions"]:
            grant["expires_at_iso"] = datetime.fromtimestamp(grant["expires_at"], timezone.utc).isoformat()
            grant["valid_now"] = bool(grant["active"] and grant["expires_at"] > now)
            grant["remaining_seconds"] = max(0, grant["expires_at"] - now) if grant["active"] else 0
        payload["turn"] = self.turns.context(history, self.memories, now)
        payload = self.prospective_payload(payload) if self.harness == "prospective" else payload
        return self.memory_payload(payload)


    def _cancel_resolved_matter_tasks(self, updates, cause):
        from prospective_control.human_workspace.tasks import TASK_UPDATE
        for matter in updates:
            if matter["status"] not in {"resolved", "dismissed"}:
                continue
            for key in matter["task_keys"]:
                row = self.tasks.rows.get(key)
                if any(m["status"] not in {"resolved", "dismissed"} and key in m["task_keys"]
                       for m in self.attention.rows.values()):
                    current = self.attention.rows[matter["key"]]
                    previous = self.audit.index[current["event_id"]]["data"].get("previous") or {}
                    handled = any(cause in self.audit.index.get(ref, {}).get("causes", [])
                                  for ref in (row.get("event_id"), row.get("last_result_event"))) if row else False
                    if row and previous.get("status") not in {"resolved", "dismissed"} and not handled:
                        self.note_user_revision(cause, [key])
                    continue
                if row and row["origin"] == "agent_inferred" and row["status"] in {"active", "paused"}:
                    update = {k: copy.deepcopy(row[k]) for k in TASK_UPDATE["properties"] if k != "expected_version"}
                    if 'memory_refs' in row:
                        update['memory_refs'] = copy.deepcopy(row['memory_refs'])
                    update.update(status="retracted", expected_version=row["version"], source_ids=matter["source_ids"])
                    self.tasks.apply(update, cause, self.world.now())
        self.pending_task_jobs = {key: job for key, job in self.pending_task_jobs.items()
            if job["key"] in self.tasks.rows and self.tasks.rows[job["key"]]["version"] == job["version"]
            and self.tasks.rows[job["key"]]["status"] == "active"}
        self.revision_pending = any(job["kind"] == "revision" for job in self.pending_task_jobs.values())


    def _sync_matter_tasks(self, cause=None):
        """Apply matter holds only to inferred follow-ups, with versioned changes."""
        from prospective_control.human_workspace.tasks import TASK_UPDATE, _iso, timestamp
        now = self.world.now()
        for key, row in list(self.tasks.rows.items()):
            if row["origin"] != "agent_inferred" or row["status"] not in {"active", "paused"}:
                continue
            owners = [m for m in self.attention.rows.values() if key in m["task_keys"]]
            held = [m for m in owners if m["status"] == "snoozed" and timestamp(m["review_at"]) > now]
            live = [m for m in owners if m["status"] not in {"resolved", "dismissed"}]
            should_hold = bool(live) and len(held) == len(live)
            closed = owners if owners and all(m["status"] in {"resolved", "dismissed"} for m in owners) else []
            marker = row.get("_matter_paused")
            if not closed and not (should_hold and row["status"] == "active") and not (marker and not should_hold):
                continue
            refs = list(dict.fromkeys([*row["source_ids"], *(m["event_id"] for m in owners)]))
            update = {k: copy.deepcopy(row[k]) for k in TASK_UPDATE["properties"] if k != "expected_version"}
            if 'memory_refs' in row:
                update['memory_refs'] = copy.deepcopy(row['memory_refs'])
            update.update(expected_version=row["version"], source_ids=refs,
                          status="retracted" if closed else "paused" if should_hold else "active")
            # A snoozed review is rescheduled, never released with stale preparation.
            if update["status"] == "active" and row["_due"] is not None and row["_due"] < now:
                if row["_expires"] is not None and row["_expires"] <= now:
                    row.pop("_matter_paused", None)
                    row["phase"] = "expired"
                    self.audit.append("agent", "task.matter_followup_expired", {"key": key},
                                      (cause or self.session_event, *refs), ("agent",))
                    continue
                update["due_at"] = _iso(now)
            self.tasks.apply(update, cause or self.session_event, now)
            self.tasks.rows[key]["_required_revision"] = self.intent_revision
            if should_hold:
                self.tasks.rows[key]["_matter_paused"] = [m["key"] for m in held]
        self.pending_task_jobs = {identity: job for identity, job in self.pending_task_jobs.items()
            if (row := self.tasks.rows.get(job["key"])) and row["version"] == job["version"]}
        self.revision_pending = any(j["kind"] == "revision" for j in self.pending_task_jobs.values())


    def perform(self, job):
        source = None
        reservation = None
        request_error = None
        try:
            if job[0] == "character":
                from prospective_control.human_workspace.characters import respond
                respond(self, job[1])
                return
            if self.model is None:
                self.model = self.model_factory(self.audit, self.key_file, self.model_name, 10000)
            # A distinct Model request preserves the actual human-mode system prompt.
            from prospective_control.human_workspace.memory_files import INSTRUCTIONS as MEMORY_INSTRUCTIONS
            from prospective_control.human_workspace.approvals import INSTRUCTIONS as APPROVAL_INSTRUCTIONS
            self.model.agent_instructions = HUMAN_INSTRUCTIONS + (TASK_INSTRUCTIONS if self.harness == "prospective" else "") + (MEMORY_INSTRUCTIONS + APPROVAL_INSTRUCTIONS if self.memory_mode == 'markdown' else '')
            self.model.context_contract_version = getattr(self, "runtime_context_version", 8) if self.memory_mode == 'markdown' else 7 if self.harness == "prospective" else 4
            if self.harness == "prospective":
                with self.lock:
                    autonomous = self.discovery_turn(job[1])
                    if not autonomous:
                        self.attention.cancel_cycle()
                    else:
                        if not self.attention.policy["enabled"]:
                            self.agent_due = None
                            return
                        # Inferred jobs and obtained read continuations retain
                        # their discovery budget across wakeups and restarts.
                        self.attention.cycle = True
                    if self.attention.cycle:
                        try:
                            self.attention.reset_window()
                            if self.attention.reviews >= self.attention.policy["reviews_per_day"]:
                                raise PermissionError("Discovery model budget exhausted")
                        except PermissionError:
                            self.attention.cancel_cycle()
                            self.attention.state = "budget_exhausted"
                            self.agent_due = None
                            return
                self.model.output_schema = output_schema(self.memory_mode == 'markdown')
                self.model.max_output_tokens = 8000
                if self.memory_mode == 'markdown' and isinstance(self.model, Model):
                    from prospective_control.human_workspace.compact_protocol import CompactProtocol, INSTRUCTIONS as COMPACT_INSTRUCTIONS
                    with self.lock:
                        self.model.protocol_adapter = getattr(self, "protocol_factory", CompactProtocol)(self, job[1])
                    self.model.agent_instructions = COMPACT_INSTRUCTIONS + getattr(self, 'environment_instructions', '')
                    self.model.output_schema = self.model.protocol_adapter.schema
                    # Reasoning tokens count toward this limit; a session may raise it (default 4000).
                    self.model.max_output_tokens = getattr(self, 'compact_max_output_tokens', 4000)
            with self.lock:
                category = "discovery" if self.attention.cycle else "explicit"
                try:
                    reservation = self.resources.reserve("model", category, "agent",
                        self.attention.review_event or self.session_event,
                        max_tokens=request_token_reserve(getattr(getattr(self.model, 'protocol_adapter', None), 'input', job[1]), self.model.agent_instructions,
                            getattr(self.model, "output_schema", None), getattr(self.model, "max_output_tokens", 2400)))
                except PermissionError:
                    self.agent_due = None
                    self.attention.cancel_cycle()
                    self.attention.state = "resource_blocked"
                    return
                if self.attention.cycle:
                    self.attention.spend("model", self.attention.review_event or self.session_event)
                self.checkpoint()
            try:
                decision, source = self.model.decide("agent", job[1])
            except ValueError as exc:
                request_error = str(exc)
                with self.lock:
                    cause = getattr(self.model, "response_event", None) or getattr(self.model, "current_request", None)
                    if self.paused or not self.enabled or self.epoch != job[2] or self.stopping.is_set():
                        self.audit.append("agent", "decision.not_applied", {
                            "reason": "input or control changed during invalid inference"}, (cause or self.session_event,))
                        self.agent_due = self.world.now()
                        return
                    self.reject_decision(exc, cause or self.session_event)
                return
            except Exception as exc:
                request_error = str(exc)
                with self.lock:
                    cause = getattr(self.model, "current_request", None) or self.session_event
                    if self.paused or not self.enabled or self.epoch != job[2] or self.stopping.is_set():
                        self.audit.append("agent", "decision.not_applied", {"reason": "input/control changed during failed inference"}, (cause,))
                        self.agent_due = self.world.now()
                        return
                    from prospective_control.human_workspace.recovery import recover
                    if recover(self, exc, cause):
                        return
                raise
            finally:
                with self.lock:
                    response_id = getattr(self.model, "response_event", None)
                    response = self.audit.index.get(response_id, {}).get("data", {})
                    self.resources.settle(reservation, usage=response.get("usage"),
                        cost_usd=response.get("cost_usd"), error=request_error,
                        cause=response_id or getattr(self.model, "current_request", None) or self.session_event)
            with self.lock:
                self.settle_events()
                if self.paused or not self.enabled or self.epoch != job[2] or self.stopping.is_set():
                    self.audit.append("agent", "decision.not_applied", {"reason": "human input, control or world changed during inference"}, (source,))
                    self.agent_due = self.world.now()
                    return
                if self.harness == "prospective" and not self.task_input_is_current(job[1]):
                    self.audit.append("agent", "decision.not_applied", {
                        "reason": "task version, occurrence or status changed during inference"}, (source,))
                    self.agent_due = self.world.now()
                    return
                try:
                    if self.harness == "prospective":
                        validate(decision, output_schema(self.memory_mode == 'markdown'))
                    validate_decision_controls("agent", decision, self.model.context_contract_version)
                    validate_decision_sources(decision, job[1])
                    for call in decision["tools"]:
                        if not isinstance(json.loads(call["arguments_json"]), dict):
                            raise ValueError("Tool arguments must be a JSON object")
                    if self.harness == "prospective":
                        self.preflight_tasks(decision, source, job[1])
                except (ValueError, PermissionError) as exc:
                    self.reject_decision(exc, source)
                    return
                # Consume only reviews actually delivered in a valid decision's input.
                # Failed/stale inference must leave review triggers available for retry.
                markdown = self.memory_mode == 'markdown'
                if markdown:
                    self.commit_markdown(decision, source, job[1])
                else:
                    self.memories.consume_reviews(datetime.fromisoformat(job[1]["current_time"]).timestamp())
                if not markdown and decision["message"] is not None:
                    self.dialogue(decision["message"], source, "assistant")
                for update in decision["memories"]:
                    try:
                        self.memories.apply(update, source)
                    except ValueError as exc:
                        self.audit.append("agent", "memory.rejected", {"update": update, "error": str(exc)},
                                          (source,), ("agent",))
                effects_ok = True
                read_revision = self.intent_revision
                for index, call in enumerate(decision["tools"]):
                    try:
                        self.tool("agent", call["name"], json.loads(call["arguments_json"]), source,
                                  call["grant_id"], call["source_ids"], action_key=f'tool:{index}')
                    except Exception:
                        effects_ok = False
                    if self.harness == "prospective" and self.intent_revision != read_revision:
                        # The remaining effects were planned before this observation.
                        # Keep old task jobs and retry with the newly obtained evidence.
                        self.audit.append("agent", "decision.context_superseded", {
                            "reason": "Obtained content changed during tool execution; remaining effects and plans withheld"},
                            (source,), ("agent",))
                        self.agent_due = self.world.now()
                        if not markdown:
                            self.turns.commit(job[1], source)
                        return
                if self.harness == "prospective" and not markdown:
                    self.apply_tasks(decision, source, job[1], effects_ok)
                if self.harness == "prospective":
                    if not markdown:
                        self.attention.apply(decision["matters"], source, self.world.now(), decision["message"] is not None)
                        self._cancel_resolved_matter_tasks(decision["matters"], source)
                        self._sync_matter_tasks(source)
                    if not decision["tools"]:
                        reviewed = self.attention.cycle or bool(decision["matters"]) or bool(decision["tasks"])
                        self.attention.cancel_cycle()
                        if reviewed:
                            self.attention.next_scan = max(self.attention.next_scan,
                                self.world.now() + self.attention.policy["interval_seconds"])
                self.agent_due = (self.world.now() if decision["tools"] else
                    self.world.now() + decision["wait_seconds"] if decision["wait_seconds"] is not None else None)
                waits = [json.loads(c["arguments_json"]).get("timeout", 0) for c in decision["tools"]
                         if c["name"] == "System.wait_for_notification"]
                if waits:
                    self.agent_due = self.world.now() + max(1, decision["wait_seconds"] or 0, *waits)
                if self.pending_task_jobs:
                    self.agent_due = self.world.now()
                elif (self.harness == "prospective" and job[1]["responsibility"]["review_due"]
                      and not decision["tools"]):
                    # Autonomous follow-up uses durable matter/task schedules,
                    # never an unbudgeted loop of finite wait_seconds.
                    self.agent_due = None
                if (markdown and getattr(self.model,'protocol_adapter',None) is not None
                        and self.turns.pending):
                    self.agent_due = self.world.now()
                if not markdown:
                    self.turns.commit(job[1], source)
                if self.harness == "prospective":
                    self.attention.mark_processed_observations(
                        [r["event_id"] for r in job[1]["history"] if r["kind"] == "tool.result"], source)
                self.transport_retries, self.retry_info = 0, None
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.enabled = False
                if self.local_commit_pending:
                    self.paused = True
                self.audit.append("runner", "session.error", {"error": self.error})
        finally:
            with self.lock:
                self.inflight = False
                self.checkpoint()


    def reject_decision(self, exc, source):
        # No message, memory, tool action or delivery cursor was committed.
        # Give the model its own validation feedback, with a finite retry budget.
        if self.stopping.is_set():
            self.audit.append("agent", "decision.not_applied", {"reason": "session closed during rejected inference"}, (source,))
            return
        self.turns.rejections += 1
        attempted = self.audit.index.get(source, {}).get("data", {}).get("decision", {})
        keys = list(dict.fromkeys([*(j["key"] for j in self.pending_task_jobs.values()),
            *(r["key"] for field in ("tasks", "task_results") for r in attempted.get(field, []))]))[:16]
        state = [{k: copy.deepcopy(self.tasks.rows[key][k]) for k in
                  ("key", "version", "occurrence", "lifecycle", "status", "phase", "event_id")}
                 for key in keys if key in self.tasks.rows]
        self.audit.append("agent", "decision.rejected", {"error": str(exc),
            "consecutive_rejections": self.turns.rejections, "limit": 3,
            "current_task_state": state,
            "effects_applied": False, "instruction": "Repair using sources in the submitted input; prior decision was not applied"},
            (source, *(r["event_id"] for r in state)), ("agent",))
        self.agent_due = self.world.now() + 1
        if self.turns.rejections >= 3:
            if getattr(self.model, 'protocol_adapter', None) is not None:
                from prospective_control.human_workspace.compact_protocol import work_signature
                self.compact_blocked = {'signature':work_signature(self),'reason':str(exc)}
                self.agent_due = None
                self.audit.append('agent','decision.work_blocked',{'error':str(exc),
                    'preserved_previous_effects':True,'existing_dispatcher_enabled':self.enabled},(source,),('agent','user'))
                chinese = response_language(self.audit) == 'zh'
                text = ('\u52a9\u624b\u8fde\u7eed\u672a\u80fd\u751f\u6210\u6709\u6548\u56de\u590d，\u672c\u8f6e\u5904\u7406\u5df2\u6682\u505c。\u4f60\u53ef\u4ee5\u7ee7\u7eed\u53d1\u9001\u4efb\u52a1\u6216\u95ee\u9898。' if chinese else
                        'This request has been paused after repeated invalid responses. You can send another task or question.')
                if any(row['status'] in {'active', 'paused'} for row in self.tasks.rows.values()):
                    text += '\u5df2\u767b\u8bb0\u7684\u4efb\u52a1\u4ecd\u7136\u4fdd\u7559。' if chinese else ' Previously registered tasks have been preserved.'
                self.dialogue(text,source,'assistant')
                return
            self.error = "Three consecutive invalid decisions: " + str(exc)
            self.enabled = False
            self.audit.append("runner", "session.error", {"error": self.error}, (source,))


