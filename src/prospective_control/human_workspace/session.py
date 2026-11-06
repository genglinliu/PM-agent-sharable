import copy
import json
import math
import shutil
import threading
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

from prospective_control.personal_world.audit import Audit, digest, save_json
from prospective_control.personal_world.memory import Memories, Permissions
from prospective_control.personal_world.contracts import (context, validate_decision_sources,
    validate_decision_controls, validate, PERMISSION)
from prospective_control.personal_world.model import Model, AGENT_INSTRUCTIONS
from prospective_control.personal_world.runner import new_run
from .snapshots import freeze_sources
from .markdown_control import MarkdownControl
from .memory_files import INSTRUCTIONS as MEMORY_INSTRUCTIONS
from .approvals import INSTRUCTIONS as APPROVAL_INSTRUCTIONS
from adapters.are_human_world.world import NativeWorld, plain
from .turns import AgentTurns
from .controller import ProspectiveControl, INSTRUCTIONS as TASK_INSTRUCTIONS, output_schema
from .resources import Resources, request_token_reserve
from .language import response_language, INSTRUCTIONS as LANGUAGE_INSTRUCTIONS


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


class HumanSession(MarkdownControl, ProspectiveControl):
    def __init__(self, repo, workspace, profile, mode, key_file, model="gpt-6-luna", model_factory=Model,
                 input_origin="human_browser", harness=None, output_root=None, discovery_config=None,
                 resource_config=None, finance_config=None, memory_mode=None):
        if mode not in {"real", "simulated"}:
            raise ValueError("Invalid time mode")
        self.repo, self.workspace, self.profile = Path(repo), Path(workspace), profile
        self.mode, self.key_file, self.model_name = mode, Path(key_file), model
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.inflight, self.enabled, self.paused = False, False, mode == "simulated"
        self.epoch, self.pending_advance, self.model = 0, 0, None
        self.tick_marker = None
        self.transport_retries, self.retry_info = 0, None
        self.model_factory = model_factory
        self.input_origin = input_origin
        state_file = self.workspace / "state.json"
        saved = json.loads(state_file.read_text()) if state_file.exists() else None
        self.directory = new_run(Path(output_root) if output_root is not None else self.repo / "outputs/RQ2/human_workspace",
                                 profile["id"] + "_" + uuid.uuid4().hex[:8])
        save_json(self.directory / "status.json", {"status": "initializing", "model": model,
            "input_origin": input_origin})
        parents = []
        previous_runs = saved["runs"] if saved else []
        for i, relative in enumerate(previous_runs):
            old = self.repo / relative / "audit.jsonl"
            audit = Audit(old, parents)
            parents.extend(audit.records)
            target = self.directory / "parents" / str(i) / "audit.jsonl"
            target.parent.mkdir(parents=True)
            shutil.copy2(old, target)
        self.audit = Audit(self.directory / "audit.jsonl", parents)
        snapshot = saved["checkpoint"] if saved else None
        local_recovered = False
        if snapshot:
            anchor = self.audit.index[snapshot["checkpoint_event"]]
            if anchor["data"]["state_hash"] != digest({k: v for k, v in snapshot.items() if k != "checkpoint_event"}):
                raise ValueError("Workspace checkpoint provenance mismatch")
            later = parents[parents.index(anchor) + 1:]
            from .local_commit import recover
            snapshot, local_recovered = recover(self.audit, snapshot, later, self.workspace)
            harmless = {'session.closed', 'session.error', 'model.response', 'model.failure', 'decision.not_applied',
                        'memory.read', 'memory.retrieved', 'memory.listed', 'memory.source_read'}
            if not local_recovered and any(r['kind'] not in harmless for r in later):
                raise ValueError("Checkpoint predates later effects; recovery needs explicit reconciliation")
        previous_memory_mode = (snapshot or {}).get('memory_mode', 'legacy')
        self.memory_mode = memory_mode or previous_memory_mode
        if self.memory_mode not in {'legacy', 'markdown'}:
            raise ValueError('Unknown memory mode')
        if previous_memory_mode == 'markdown' and self.memory_mode != 'markdown':
            raise ValueError('Markdown is authoritative; restore an archived legacy workspace to change modes')
        previous_finance = snapshot.get('finance_config') if snapshot else None
        self.finance_config = copy.deepcopy(finance_config if finance_config is not None else previous_finance)
        finance_source_change = None
        if previous_finance and finance_config and previous_finance != finance_config:
            if (previous_finance.get('mode') != 'live' or finance_config.get('mode') != 'live'
                    or any(previous_finance.get(key) != finance_config.get(key) for key in ('seed_file', 'cashflows_file'))):
                raise ValueError('Use a new workspace when changing account seeds, cashflows or replay configuration')
            finance_source_change = {'previous_configuration': previous_finance,
                                     'configuration': self.finance_config}
            snapshot = copy.deepcopy(snapshot)
            snapshot['world'].pop('finance_feed', None)
        self.world = NativeWorld(self.audit, profile, profile["seed"], snapshot["world"] if snapshot else None,
                                 time_mode=mode, finance_config=self.finance_config, repo=self.repo)
        self.memories = Memories(self.audit, "agent", snapshot["memories"] if snapshot else None)
        self.permissions = Permissions(self.audit, snapshot["permissions"] if snapshot else None)
        self.events = copy.deepcopy(snapshot["events"] if snapshot else [])
        pending = snapshot.get("pending_advance", 0) if snapshot else 0
        self.pending_advance = pending if mode == "simulated" else 0
        self.characters = copy.deepcopy(snapshot["characters"] if snapshot else {})
        self.character_jobs = copy.deepcopy(snapshot["character_jobs"] if snapshot else [])
        self.default_setup = copy.deepcopy(snapshot.get("default_setup")) if snapshot else None
        self.agent_due = snapshot["agent_due"] if snapshot else self.world.now()
        self.compact_blocked = copy.deepcopy((snapshot or {}).get('compact_blocked'))
        self.runs = previous_runs + [str(self.directory.relative_to(self.repo))]
        self.session_event = self.audit.append("runner", "session.open", {"mode": mode,
            "clock_policy": "wall_clock" if mode == "real" else "manual_simulated",
            "identity": profile, "parent_runs": previous_runs, "input_origin": input_origin,
            "qualification": "developer_self_use_human_in_simulated_world" if input_origin == "human_browser"
            else "automated_development_diagnostic_not_human_participant"})
        self.finance_initialized = bool(snapshot and snapshot.get('finance_initialized'))
        if finance_source_change:
            canceled = []
            for proposal in self.world.finance.ledger.state['proposals'].values():
                if proposal['kind'] == 'order' and proposal['status'] in {'pending', 'approved'}:
                    proposal['status'] = 'superseded'
                    canceled.append(proposal['id'])
            self.audit.append('builder', 'finance.source_reconfigured', {
                **finance_source_change, 'superseded_order_proposals': canceled,
                'account_balances_and_history_preserved': True}, (self.session_event,))
        if self.finance_config and not self.finance_initialized:
            source = self.audit.append('builder', 'finance.initial_configuration', {
                'configuration': self.finance_config,
                'qualification': 'developer_authored_simulated_accounts_with_public_market_data'}, (self.session_event,))
            path = self.finance_config.get('cashflows_file')
            if path:
                setup = json.loads((self.repo / path).read_text())
                save_json(self.directory / 'finance_cashflows.json', setup)
                for item in setup.get('events', []):
                    self.events.append({'id': uuid.uuid4().hex, 'at': self.world.now() + item['after_seconds'],
                        'name': 'Bank.post_cashflow', 'arguments': {k: item[k] for k in ('account_id', 'amount', 'description')},
                        'cause': source})
            self.finance_initialized = True
        from .attention import Attention
        self.attention = Attention(self.audit, snapshot.get("attention") if snapshot else None, discovery_config)
        self.resources = Resources(self.audit, snapshot.get("resources") if snapshot else None, resource_config)
        self.init_tasks(snapshot, harness)
        if self.memory_mode == 'markdown' and self.harness != 'prospective':
            raise ValueError('Markdown memory requires the prospective harness; periodic remains an explicit legacy baseline')
        if snapshot and mode == "real":
            current = self.world.now()
            self.audit.append("runner", "clock.reconciled", {"policy": "wall_clock",
                "previous_world_time": snapshot["world"]["now"], "current_world_time": current,
                "difference_seconds": current - snapshot["world"]["now"],
                "previous_time_mode": snapshot["world"].get("time_mode", "legacy_unspecified"),
                "historical_timestamps_rewritten": False}, (self.session_event, snapshot["checkpoint_event"]))
        from .characters import recover_jobs
        recover_jobs(self)
        self.turns = AgentTurns(self.audit, self.session_event, snapshot.get("turn_state") if snapshot else None)
        self.init_markdown(snapshot)
        from .approvals import Approvals
        self.approvals = Approvals(self, (snapshot or {}).get('approvals'))
        if snapshot and snapshot.get("experience"):
            retired = [event for event in self.events if "scenario_update" in event]
            self.events = [event for event in self.events if "scenario_update" not in event]
            self.audit.append("runner", "workspace.legacy_timer_removed", {
                "previous_state": snapshot["experience"].get("state"), "content_preserved": True,
                "retired_timed_events": retired}, (self.session_event,))
        if pending and mode != "simulated":
            self.audit.append("runner", "control.advance_canceled", {
                "remaining_seconds": pending, "reason": "workspace reopened in real time"}, (self.session_event,))
        paths = []
        for folder in ("src/prospective_control/personal_world", "src/prospective_control/human_workspace",
                       "adapters/are_human_world", "adapters/are_finance"):
            paths.extend(sorted((self.repo / folder).rglob("*.py")))
        paths += [self.repo / "src/prospective_control/agent.py",
                  self.repo / "experiments/RQ2/run_human_workspace.py",
                  self.repo / "experiments/RQ2/human_workspace.sh",
                  self.repo / "environments/are_personal_world/requirements.lock.txt"]
        paths.extend(sorted((self.repo / "src/prospective_control/human_workspace/web").glob("*")))
        paths.extend(p for p in (self.repo / "experiments/RQ2/run_mobile_workspace.py",
                                self.repo / "experiments/RQ2/mobile_workspace.sh") if p.exists())
        if self.finance_config:
            paths.extend(self.repo / self.finance_config[key] for key in ('seed_file', 'cashflows_file', 'replay_file', 'bootstrap_file', 'instruments_file')
                         if self.finance_config.get(key))
        if self.memory_mode == 'markdown':
            tokenizer_manifest = self.repo / 'data/tokenizers/o200k_base/encoding.json'
            if tokenizer_manifest.exists():
                paths.append(tokenizer_manifest)
        freeze_sources(self.directory, self.repo, paths)
        save_json(self.directory / "config.json", {"schema_version": "human_workspace_v1", "model": model,
            "context_contract_version": 15 if self.memory_mode == 'markdown' else 7 if self.harness == "prospective" else 4,
            "canonical_runtime_version": 8 if self.memory_mode == 'markdown' else None,
            'memory_mode': self.memory_mode,
            'memory_tokenizer': {'encoding': self.memory_files.tokens.encoding.name,
                'policy': self.memory_files.tokens.policy} if self.memory_files else None,
            "discovery_policy": self.attention.policy,
            "resource_policy": self.resources.policy,
            "harness": self.harness, "invalid_decision_limit": 3, "transient_generation_retries": 2,
            "delivery_progress": "persisted public-history cursor; does not assert task completion",
            "backend": "openai", "input_origin": input_origin,
            "human_user": input_origin == "human_browser", "time_mode": mode, "identity": profile,
            "seed": profile["seed"], "model_seed": None, "model_seed_support": "unsupported_not_sent",
            "max_agent_attempts_per_session": 10000,
            "character_limits": {"tool_turns_per_delivery": 6, "causal_hops": 6, "deliveries_per_root": 24},
            "clock_policy": "wall_clock" if mode == "real" else "manual_simulated",
            "resume": ("system clock during pause/downtime; overdue events processed on resume; absolute timestamps retained"
                       if mode == "real" else "world clock frozen during pause/downtime") +
                      "; checkpoint recovery, not atomic crash replay",
            "source_version_policy": "each session freezes current implementation; no unchanged-policy evaluation claim",
            "upstream_version": "meta-agents-research-environments==1.2.0"})
        from .characters import INSTRUCTIONS as CHARACTER_INSTRUCTIONS
        from .compact_protocol import INSTRUCTIONS as COMPACT_INSTRUCTIONS
        save_json(self.directory / "prompts.json", {"agent": COMPACT_INSTRUCTIONS if self.memory_mode == 'markdown' else HUMAN_INSTRUCTIONS +
            (TASK_INSTRUCTIONS if self.harness == "prospective" else "") +
            (MEMORY_INSTRUCTIONS + APPROVAL_INSTRUCTIONS if self.memory_mode == 'markdown' else ''), "characters": CHARACTER_INSTRUCTIONS})
        from importlib.metadata import distributions
        save_json(self.directory / "dependencies.json", sorted([
            {"name": d.metadata["Name"], "version": d.version} for d in distributions()], key=lambda r: r["name"]))
        import are.simulation
        import hashlib
        from importlib.metadata import version
        upstream = Path(are.simulation.__file__).parent
        hashes = {str(source.relative_to(upstream)): hashlib.sha256(source.read_bytes()).hexdigest()
                  for source in sorted(upstream.rglob("*.py"))}
        lock = self.repo / "environments/are_personal_world/requirements.lock.txt"
        save_json(self.directory / "upstream_are.json", {
            "distribution": "meta-agents-research-environments",
            "version": version("meta-agents-research-environments"),
            "source_policy": "installed source hashes; dependency code is not copied",
            "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(), "hashes": hashes})
        self.error = None
        self.acknowledge_permission_receipts(recovered=True)
        self.checkpoint()

    def start_thread(self):
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()
        if self.world.finance and self.world.finance.feed.mode == 'live':
            self.finance_thread = threading.Thread(target=self.collect_financial_data, daemon=True)
            self.finance_thread.start()

    def collect_financial_data(self):
        """Provider I/O never holds the model/controller lock or grants source access."""
        finance = self.world.finance
        interval = max(60, float(self.finance_config.get('refresh_seconds', 3600)))
        while not self.stopping.is_set():
            batch = finance.feed.collect()
            with self.lock:
                if self.stopping.is_set():
                    return
                finance.feed.publish(batch)
                self.audit.append('runner', 'finance.sources_collected', batch, (self.session_event,))
                self.checkpoint()
            finance.feed.request_refresh.wait(interval)
            finance.feed.request_refresh.clear()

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

    def input_event(self, kind, data, actor="user"):
        return self.audit.append(actor, kind, {**data, "origin": self.input_origin}, visible=(actor,))

    def dialogue(self, text, cause, role="user", action_key=None, feedback=None):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Message cannot be empty")
        event = self.audit.append("user" if role == "user" else "agent", "dialogue",
            {"role": role, "text": text, **({'action_key': action_key} if action_key else {}),
             **({'feedback':feedback} if feedback else {})},
            (cause,*([feedback['target_event_id']] if feedback else [])), ("agent", "user"))
        # Mirror the normal chat in native AUI; do not use its blocking proxy.
        from are.simulation.apps.agent_user_interface import Sender
        self.world.apps["AssistantChat"]._send_message(Sender.USER if role == "user" else Sender.AGENT, text)
        return event

    def command(self, kind, data):
        with self.lock:
            if self.stopping.is_set():
                raise ValueError("Workspace is closing")
            if self.local_commit_pending:
                raise ValueError('Local memory publication needs recovery; close and reopen this workspace')
            self.settle_events()
            operation_result = None
            cause = self.input_event("human.feedback_input" if kind == "feedback" else "human." + kind,
                data, "builder" if kind in {"schedule", "character"} or kind == "tool" and data.get("role") == "builder" else "user")
            if kind == "chat":
                message = self.dialogue(data["text"], cause)
                self.attention.cancel_cycle()
                self.note_user_revision(message)
                self.epoch += 1
                self.agent_due = self.world.now()
            elif kind == "permission":
                change = data["change"]
                validate(change, PERMISSION)
                if change["operation"] == "grant" and change["targets"] != ["*"]:
                    raise ValueError("This interface grants exact operations for application-wide '*' targets")
                allowed = {r["name"] for r in self.world.catalog("agent") if r["requires_permission"]}
                if change["operation"] == "grant" and (not change["tools"] or
                        not set(change["tools"]).issubset(allowed) or not 0 < change["duration_seconds"] <= 86400):
                    raise ValueError("Permission needs available operations and a lifetime of 1..86400 seconds")
                if change["operation"] == "revoke" and change["grant_id"] not in self.permissions.rows:
                    raise ValueError("Unknown permission")
                message = data.get("message") or ("I revoke this permission." if change["operation"] == "revoke" else
                    "I authorize these application operations: " + ", ".join(change["tools"]) +
                    f"; targets {change['targets']}; for {change['duration_seconds']} world seconds.")
                message_id = self.dialogue(message, cause)
                self.permissions.change(change, message_id, cause, allowed)
                self.attention.cancel_cycle()
                self.attention.next_scan = self.world.now()
                self.note_user_revision(message_id)
                self.epoch += 1
                self.agent_due = self.world.now()
                self.acknowledge_permission_receipts()
            elif kind == "tool":
                actor = data.get("role", "user")
                if actor not in {"user", "builder"}:
                    raise ValueError("Invalid human tool role")
                result_id = self.tool(actor, data["name"], data.get("arguments", {}), cause)
                operation_result = self.audit.index[result_id]
                self.epoch += 1
            elif kind == 'finance_refresh':
                if not self.world.finance or self.world.finance.feed.mode != 'live':
                    raise ValueError('Source refresh requires a live finance workspace')
                self.world.finance.feed.request_refresh.set()
            elif kind == 'action_decision':
                receipt = self.approvals.decide(data['proposal_id'], data['approved'], cause)
                row = self.approvals.rows[data['proposal_id']]
                message = self.dialogue(('Confirmed and executed: ' if data['approved'] else 'Rejected: ') + row['reason'],
                    receipt.get('tool_result_event', cause))
                self.note_user_revision(message)
                self.agent_due = self.world.now()
                self.epoch += 1
            elif kind == 'finance_decision':
                if not self.world.finance or not isinstance(data.get('approved'), bool):
                    raise ValueError('A specific financial confirmation decision is required')
                ledger = self.world.finance.ledger
                proposal = ledger.decide(data['proposal_id'], data['approved'], cause)
                confirmed = self.audit.append('user', 'finance.action_confirmation', {
                    'proposal': proposal, 'approved': data['approved']}, (cause,), ('agent', 'user'))
                if data['approved']:
                    name = 'Bank.execute_transfer' if proposal['kind'] == 'transfer' else 'Brokerage.execute_order'
                    self.checkpoint()
                    result_id = self.tool('user', name, {'proposal_id': proposal['id']}, confirmed)
                    operation_result = self.audit.index[result_id]
                message = self.dialogue(('Confirmed and executed local simulation: ' if data['approved']
                    else 'Rejected local financial proposal: ') + proposal['reason'], confirmed)
                self.note_user_revision(message)
                self.agent_due = self.world.now()
                self.epoch += 1
            elif kind == "feedback":
                target = data["event_id"]
                if target not in self.audit.index:
                    raise ValueError("Unknown feedback target")
                self.audit.append("user", "human.feedback", data, (cause, target), ("user",))
                if data.get("share"):
                    if 'user' not in self.audit.index[target]['visible_to']:
                        raise ValueError('Shared feedback must refer to a user-visible event')
                    message = self.dialogue(data["text"], cause,feedback={'target_event_id':target,
                        'target_text':self.audit.index[target]['data'].get('text'),
                        'meaning':'Explicit feedback about this delivered context; scope comes from the user, never an access grant'})
                    self.note_user_revision(message)
                    self.epoch += 1
                    self.agent_due = self.world.now()
            elif kind == "matter":
                row = self.attention.rows.get(data["key"])
                if row is None or row["version"] != data["expected_version"]:
                    raise ValueError("Matter version changed; refresh before controlling it")
                if data["status"] not in {"snoozed", "open", "resolved", "dismissed"}:
                    raise ValueError("Unknown matter control")
                from .attention import MATTER_UPDATE
                from .tasks import _iso
                update = {k: copy.deepcopy(row[k]) for k in MATTER_UPDATE["properties"] if k != "expected_version"}
                update.update(expected_version=row["version"], status=data["status"], question=None,
                              review_at=_iso(self.world.now()+3600) if data["status"] == "snoozed" else None)
                if self.memory_mode == 'markdown':
                    update['memory_refs'] = copy.deepcopy(row.get('memory_refs', []))
                # Validate retained evidence before publishing a successful control.
                self.attention.validate_updates([update], self.world.now())
                message = self.dialogue(data["status"] + ": " + row["text"], cause)
                update["source_ids"] = list(dict.fromkeys([*update["source_ids"], message]))
                self.attention.apply([update], message, self.world.now(), False)
                self._cancel_resolved_matter_tasks([update], message)
                self._sync_matter_tasks(message)
                self.attention.cancel_cycle()
                self.note_user_revision(message, update["task_keys"])
                self.epoch += 1
                self.agent_due = self.world.now()
            elif kind == "responsibility":
                if not isinstance(data.get("enabled"), bool):
                    raise ValueError("Responsibility enabled must be true or false")
                self.attention.policy["enabled"] = data["enabled"]
                self.attention.cancel_cycle()
                if data["enabled"]:
                    self.attention.next_scan = self.world.now()
                self.epoch += 1
            elif kind == "task":
                if self.harness != "prospective":
                    raise ValueError("Task controls require the prospective harness")
                row = self.tasks.rows.get(data["key"])
                if row is None or data["expected_version"] != row["version"]:
                    raise ValueError("Task version changed; refresh before controlling it")
                if data["status"] not in {"active", "paused", "retracted"}:
                    raise ValueError("Task control must resume, pause or cancel")
                message = self.dialogue(f'{data["status"]}: {row["text"]}', cause)
                from .tasks import TASK_UPDATE
                update = {key: copy.deepcopy(row[key]) for key in TASK_UPDATE["properties"] if key != "expected_version"}
                update.update(status=data["status"], expected_version=row["version"], source_ids=[message])
                if 'memory_refs' in row:
                    update['memory_refs'] = copy.deepcopy(row['memory_refs'])
                self.tasks.apply(update, message, self.world.now(), actor="user")
                self.note_user_revision(message, [row["key"]])
                self.epoch += 1
                self.agent_due = self.world.now()
            elif kind == "schedule":
                delay = float(data["after_seconds"])
                if not math.isfinite(delay) or delay < 0:
                    raise ValueError("Delay must be finite and nonnegative")
                if data["name"] not in {t["name"] for t in self.world.catalog("builder")}:
                    raise ValueError("Unknown world editing operation")
                self.events.append({"id": uuid.uuid4().hex, "at": self.world.now() + delay,
                    "name": data["name"], "arguments": data.get("arguments", {}), "cause": cause})
            elif kind == "character":
                from .characters import configure
                configure(self, data, cause)
            elif kind == "control":
                action = data["action"]
                if action in {"pause", "resume"}:
                    self.paused = action == "pause"
                    self.epoch += 1
                elif action == "agent_on":
                    self.enabled = True
                    self.error = None
                    self.turns.activation = True
                    self.turns.rejections = 0
                    self.transport_retries, self.retry_info = 0, None
                    self.agent_due = self.world.now()
                elif action == "agent_off":
                    self.retry_info = None
                    self.enabled = False
                    self.epoch += 1
                elif action == "advance":
                    seconds = float(data["seconds"])
                    if self.mode != "simulated" or not math.isfinite(seconds) or not 0 < seconds <= 86400:
                        raise ValueError("Manual advance requires simulated mode and 0..86400 seconds")
                    self.pending_advance += seconds
                    self.paused = False
                elif action == "cancel_advance":
                    self.audit.append("user", "control.advance_canceled", {
                        "remaining_seconds": self.pending_advance, "reason": "human requested"}, (cause,))
                    self.pending_advance = 0
                else:
                    raise ValueError("Unknown control")
            elif kind == "debug_view":
                self.audit.append("user", "developer.debug_view", {"contaminates_blind_user_evidence": True}, (cause,))
            else:
                raise ValueError("Unknown command")
            self.checkpoint()
            result = self.view()
            if operation_result is not None:
                result["operation_result"] = operation_result
            return result

    def tool(self, actor, name, arguments, cause, grant=None, sources=(), action_key=None):
        arguments = copy.deepcopy(arguments)
        event = self.audit.append(actor, "tool.call", {"name": name, "arguments": arguments,
            "grant_id": grant, "source_ids": list(sources), 'action_key': action_key}, (cause,))
        row = self.world.registry.get(name)
        before = None
        checked_grant = None
        reservation = None
        discovery_query = False
        category = self.operation_category(actor, cause) if actor == "agent" or actor.startswith("character:") else None
        try:
            if actor == 'agent':
                self.audit.sources('agent', sources)
            if actor == 'agent' and self.memory_mode == 'markdown' and name == 'Action.propose':
                result = self.approvals.propose(**arguments, source=cause, sources=sources)
                return self.audit.append('agent', 'tool.result', {'tool': name, 'status': 'ok',
                    'result': result, 'world_version': self.world.version}, (event,), ('agent',))
            if actor == 'agent' and name.startswith('Memory.'):
                result = self.memory_tool(name, arguments, cause, sources)
                return self.audit.append('agent', 'tool.result', {'tool': name, 'status': 'ok',
                    'result': result, 'world_version': self.world.version}, (event,), ('agent',))
            if actor == 'agent' and name == 'Capabilities.describe' and self.memory_mode == 'markdown':
                from .compact_protocol import business_schema
                query=arguments['query'].casefold().split()
                rows=[{'name':cap['name'],'description':cap['description'],'arguments':business_schema(cap),
                       'requires_permission':cap['requires_permission'],'confirmation_policy':cap.get('confirmation_policy','none')}
                      for cap in self.world.catalog('agent') if not query or any(term in (cap['name']+' '+cap['description']).casefold() for term in query)]
                return self.audit.append('agent','tool.result',{'tool':name,'status':'ok',
                    'result':{'operations':rows[:12],'truncated':len(rows)>12}},(event,),('agent',))
            if row is None:
                raise ValueError("Unknown operation")
            if actor == "agent":
                self.audit.sources("agent", sources)
                cap = next(t for t in self.agent_tools() if t["name"] == name)
                if category == "discovery" and name == "AssistantChat.send_message_to_user":
                    raise PermissionError("Autonomous contact must use a message with a linked matter")
                if (self.harness == "prospective" and category == "discovery" and not cap["write"]
                        and cap["app"] not in {"System", "AssistantChat"}):
                    discovery_query = True
                    status = self.attention.query_status(name, arguments, self.world.now())
                    if not status["allowed"]:
                        raise PermissionError("Discovery query blocked: " + status["reason"])
                if cap["requires_permission"]:
                    checked_grant = self.permissions.check(grant, name, ["*"])
                if (self.memory_mode == 'markdown' and cap.get('confirmation_policy') == 'specific'
                        and not self.approvals.permits(name, arguments, grant)):
                    raise PermissionError('This exact operation needs a user-confirmed Action.propose first')
                if row["write"]:
                    if arguments.pop("world_version", None) != self.world.version or not sources:
                        raise ValueError("Write requires fresh obtained evidence and world_version")
                    for memory in self.memories.rows.values():
                        if memory["event_id"] in sources and (memory["status"] != "active" or self.memories.blocked(memory["key"])):
                            raise ValueError("Write cites inactive memory")
            before = self.world.snapshot()["apps"]
            if (actor == "agent" or actor.startswith("character:")) and not row["write"]:
                reservation = self.resources.reserve("query", category, actor, event, list(sources))
                if discovery_query:
                    self.attention.spend("query", cause, tool=name, arguments=arguments, now=self.world.now())
                self.checkpoint()
            self.world.cause = event
            result = self.world.execute(name, arguments, actor if actor in {"agent", "user"} else "builder")
            after = self.world.snapshot()["apps"]
            if before != after:
                self.world.version += 1
            outcome = self.audit.append(actor, "tool.result", {"tool": name, "status": "ok",
                "result": result, "world_version": self.world.version},
                (event, *sources, *((checked_grant["event_id"],) if checked_grant else ())), (actor,))
            if reservation:
                self.resources.settle(reservation, cause=outcome)
            if (actor == "agent" and self.harness == "prospective" and not row["write"]
                    and cap["app"] not in {"System", "AssistantChat"}
                    and self.audit.index[cause]["kind"] == "model.decision"):
                # Compiled monitors retain their declared event semantics. Broader
                # cross-source impact review belongs to obtained discovery reads.
                changed = self.attention.observe(name, arguments, result, outcome,
                    new_source=any(t["status"] == "active" for t in self.tasks.rows.values()))
                if changed:
                    self.note_user_revision(changed)
            if before != after:
                self.audit.append("world", "world.tool_effect", {"actor": actor, "tool": name,
                    "before_hash": digest(before), "after": after, "version": self.world.version}, (outcome,))
            from .characters import observe_outgoing
            observe_outgoing(self, name, arguments, before, after, outcome)
            if name == "AssistantChat.send_message_to_user" and actor == "agent":
                self.audit.append("agent", "dialogue", {"role": "assistant", "text": arguments.get("content", "")},
                                  (outcome,), ("agent", "user"))
            if name == "AssistantChat.send_message_to_agent" and actor == "user":
                message = self.audit.append("user", "dialogue", {"role": "user", "text": arguments.get("content", "")},
                                  (outcome,), ("agent", "user"))
                self.note_user_revision(message)
                self.agent_due = self.world.now()
            return outcome
        except Exception as exc:
            if reservation and self.resources.reservations[reservation]["status"] == "reserved":
                self.resources.settle(reservation, error=str(exc), cause=event)
            if before is not None:
                after = self.world.snapshot()["apps"]
                if before != after:
                    self.world.version += 1
                    self.epoch += 1
                    self.audit.append("world", "world.partial_effect", {"actor": actor, "tool": name,
                        "before_hash": digest(before), "after": after, "version": self.world.version,
                        "error": str(exc)}, (event,))
            public_error = str(exc)
            if actor == "agent" or actor.startswith("character:"):
                public_error = public_error.replace(str(self.world.apps["Files"].tmpdir), "[workspace]")
            error_sources = (event,)
            if public_error != str(exc):
                raw_error = self.audit.append(actor, "tool.error", {"tool": name, "error": str(exc)}, (event,))
                error_sources += (raw_error,)
            self.audit.append(actor, "tool.result", {"tool": name, "status": "rejected", "error": public_error,
                "world_version": self.world.version}, error_sources, (actor,))
            raise
        finally:
            self.world.cause = None

    def _cancel_resolved_matter_tasks(self, updates, cause):
        from .tasks import TASK_UPDATE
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
        from .tasks import TASK_UPDATE, _iso, timestamp
        now = self.world.now()
        for key, row in list(self.tasks.rows.items()):
            if row["origin"] != "agent_inferred" or row["status"] not in {"active", "paused"}:
                continue
            owners = [m for m in self.attention.rows.values() if key in m["task_keys"]]
            held = [m for m in owners if m["status"] == "snoozed" and timestamp(m["review_at"]) > now]
            closed = owners if owners and all(m["status"] in {"resolved", "dismissed"} for m in owners) else []
            marker = row.get("_matter_paused")
            if not closed and not (held and row["status"] == "active") and not (marker and not held):
                continue
            refs = list(dict.fromkeys([*row["source_ids"], *(m["event_id"] for m in owners)]))
            update = {k: copy.deepcopy(row[k]) for k in TASK_UPDATE["properties"] if k != "expected_version"}
            if 'memory_refs' in row:
                update['memory_refs'] = copy.deepcopy(row['memory_refs'])
            update.update(expected_version=row["version"], source_ids=refs,
                          status="retracted" if closed else "paused" if held else "active")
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
            if held and not closed:
                self.tasks.rows[key]["_matter_paused"] = [m["key"] for m in held]
        self.pending_task_jobs = {identity: job for identity, job in self.pending_task_jobs.items()
            if (row := self.tasks.rows.get(job["key"])) and row["version"] == job["version"]}
        self.revision_pending = any(j["kind"] == "revision" for j in self.pending_task_jobs.values())

    def checkpoint(self):
        if getattr(self, 'local_commit_pending', None):
            # Keep the earlier durable checkpoint as the recovery anchor.
            return
        state = {"world": self.world.snapshot(), "memories": self.memories.rows,
            "permissions": self.permissions.rows, "agent_due": self.agent_due,
            "events": self.events, "characters": self.characters, "character_jobs": self.character_jobs,
            "pending_advance": self.pending_advance, "turn_state": self.turns.snapshot(), "default_setup": self.default_setup,
            "attention": self.attention.snapshot(), "resources": self.resources.snapshot(),
            "finance_config": self.finance_config, "finance_initialized": self.finance_initialized,
            'memory_mode': self.memory_mode,
            'memory_files': self.memory_files.snapshot() if self.memory_files is not None else None,
            'approvals': self.approvals.snapshot(),
            'compact_blocked': self.compact_blocked,
            **self.task_snapshot()}
        event = self.audit.append("runner", "runner.checkpoint", {"state_hash": digest(state)})
        save_json(self.directory / "checkpoint.json", {**state, "checkpoint_event": event})
        save_json(self.workspace / "state.json", {"runs": self.runs, "checkpoint": {**state, "checkpoint_event": event}})
        save_json(self.directory / "status.json", {"status": "open", "paused": self.paused,
            "agent_enabled": self.enabled, "error": self.error})

    def view(self):
        # Polling views carry binary metadata; explicit tool responses and raw
        # checkpoints retain exact bytes. Large attachments are not re-sent on
        # every browser refresh.
        def preview(value):
            if isinstance(value, dict):
                if set(value) == {"$dict"}:
                    return {"$dict": {k: preview(v) for k, v in value["$dict"].items()}}
                if set(value) == {"$bytes", "sha256"}:
                    encoded = value["$bytes"]
                    return {"sha256": value["sha256"], "bytes": len(encoded) * 3 // 4 - (len(encoded) - len(encoded.rstrip("="))),
                            "content": "Use an explicit file/attachment operation to retrieve content"}
                return {k: preview(v) for k, v in value.items()}
            if isinstance(value, list):
                return [preview(v) for v in value]
            return value
        result = { "retry": self.retry_info, "workspace": self.profile, "mode": self.mode, "now": self.world.now(), "paused": self.paused,
            "responsibility": self.attention.view(self.world.now()), "matters": self.attention.public(),
            "resources": self.resources.view(),
            "harness": self.harness, "tasks": self.tasks.public(), "monitoring": self.monitors.public(),
            "enabled": self.enabled, "inflight": self.inflight, "error": self.error,
            "pending_advance": self.pending_advance, "world_version": self.world.version,
            "apps": self.world.snapshot()["apps"], "tools": self.world.catalog("user"),
            "agent_tools": self.world.catalog("agent"),
            "builder_tools": self.world.catalog("builder"), "grants": self.permissions.public(),
            "dialogue": [r for r in self.audit.history("user") if r["kind"] == "dialogue"],
            "feedback": [{"id": r["event_id"], "event_id": r["data"].get("event_id"),
                          "rating": r["data"].get("rating", "other"),
                          "text": r["data"].get("text", ""), "share": r["data"].get("share", False)}
                         for r in self.audit.index.values()
                         if r["kind"] == "human.feedback" and "user" in r["visible_to"]],
            "results": [r for r in self.audit.history("user") if r["kind"] == "tool.result"][-20:],
            "builder_results": [{"event_id": r["event_id"], "data": r["data"]} for r in self.audit.records
                                if r["actor"] == "builder" and r["kind"] == "tool.result"][-10:],
            "events": self.events, "characters": self.characters,
            "character_jobs": self.character_jobs,
            "activity": [{"event_id": r["event_id"], "time": r["time"], "tool": r["data"]["tool"],
                          "status": r["data"]["status"]} for r in self.audit.index.values()
                         if r["actor"] == "agent" and r["kind"] == "tool.result"][-60:],
            "notifications": self.world.snapshot()["apps"].get("Notifications", []),
            "usage": {"requests": sum(r["kind"] == "model.request" for r in self.audit.records),
                      "responses": sum(r["kind"] == "model.response" for r in self.audit.records)},
            "run": str(self.directory.relative_to(self.repo)),
            "audit_head": self.audit.records[-1]["hash"] if self.audit.records else None}
        result['finance'] = self.world.finance.view(self.world.now()) if self.world.finance else None
        result['approvals'] = list(self.approvals.snapshot().values())
        result['memory_mode'] = self.memory_mode
        revisions = {j["key"] for j in self.pending_task_jobs.values() if j["kind"] == "revision"}
        for task in result["tasks"]:
            row = self.tasks.rows[task["key"]]
            task["revision_pending"] = task["key"] in revisions
            task["blocked_reason"] = ("matter_snoozed" if row.get("_matter_paused") else
                "revision_pending" if task["revision_pending"] else
                "dependency_blocked" if self.tasks.blocked(task["key"]) else
                row["phase"] if row["phase"] in {"failed", "expired", "deadline_missed"} else None)
        return preview(result)

    def loop(self):
        while not self.stopping.wait(0.1):
            job = None
            with self.lock:
                if self.paused:
                    continue
                try:
                    self.settle_events()
                    self.service_tasks()
                    now = self.world.now()
                    from .characters import next_job
                    job = next_job(self) if not self.inflight else None
                    due = self.memories.next_review()
                    markdown_due = self.next_markdown_review()
                    if markdown_due is not None:
                        due = min(due, markdown_due) if due is not None else markdown_due
                    if due is not None:
                        self.agent_due = min(self.agent_due, due) if self.agent_due is not None else due
                    if self.retry_info:
                        self.agent_due = max(self.agent_due or 0, self.retry_info["retry_at"])
                    if job is None and not self.inflight and self.enabled and self._agent_ready(now):
                        job = ("agent", self.payload(), self.epoch)
                    if job is None and not self.inflight and self.mode == "simulated" and self.pending_advance:
                        candidates = [now + min(30, self.pending_advance)]
                        candidates += [e["at"] for e in self.events if e["at"] > now]
                        native_due = self.world.env.get_next_event_time()
                        if native_due is not None and native_due > now:
                            candidates.append(native_due)
                        candidates += [r.due_datetime.timestamp() for r in self.world.apps["Reminders"].reminders.values()
                                       if r.due_datetime.timestamp() > now and not r.already_notified]
                        if self.enabled and self.agent_due is not None and self.agent_due > now:
                            candidates.append(self.agent_due)
                        task_due = self.next_task_time(now)
                        if task_due is not None:
                            candidates.append(task_due)
                        delta = min(candidates) - now
                        self.world.env.time_manager.add_offset(delta)
                        self.pending_advance = max(0, self.pending_advance - delta)
                        self.checkpoint()
                    if self.mode == "simulated" and not self.pending_advance and job is None:
                        # Time stays still; messages can still wake the agent at now.
                        pass
                    if job:
                        self.inflight = True
                except Exception as exc:
                    self.error = str(exc)
                    self.enabled = False
                    self.audit.append("runner", "session.error", {"error": self.error})
                    self.checkpoint()
            if job:
                # Model I/O never owns the controller thread or application lock.
                # Real-time events and human revocation continue during inference.
                self.model_thread = threading.Thread(target=self.perform, args=(job,), daemon=True)
                self.model_thread.start()

    def settle_events(self):
        """Apply due world events before a model decision can commit.

        Native time-based notification checks are real logged invocations, but
        a successful read with no state change must not invalidate inference.
        """
        if self.paused:
            return
        now = self.world.now()
        marker = (int(now * 2) if self.mode == "real" else now, self.world.version)
        if marker != self.tick_marker:
            before = self.world.snapshot()["apps"]
            self.world.env.tick()
            after = self.world.snapshot()["apps"]
            if before != after:
                self.world.version += 1
                self.epoch += 1
                self.audit.append("world", "world.tick_effect", {"before_hash": digest(before),
                    "after": after, "version": self.world.version}, (self.world.initial_event,))
                self.checkpoint()
            self.tick_marker = (int(now * 2) if self.mode == "real" else now, self.world.version)
        for event in sorted(self.events, key=lambda row: row["at"]):
            if event["at"] <= now:
                self.events.remove(event)
                try:
                    from .characters import apply_event
                    apply_event(self, event)
                except Exception as exc:
                    self.audit.append("world", "scheduled.failure", {"event": event, "error": str(exc)}, (event["cause"],))
                self.epoch += 1
                self.checkpoint()

    def perform(self, job):
        source = None
        reservation = None
        request_error = None
        try:
            if job[0] == "character":
                from .characters import respond
                respond(self, job[1])
                return
            if self.model is None:
                self.model = self.model_factory(self.audit, self.key_file, self.model_name, 10000)
            # A distinct Model request preserves the actual human-mode system prompt.
            from .memory_files import INSTRUCTIONS as MEMORY_INSTRUCTIONS
            from .approvals import INSTRUCTIONS as APPROVAL_INSTRUCTIONS
            self.model.agent_instructions = HUMAN_INSTRUCTIONS + (TASK_INSTRUCTIONS if self.harness == "prospective" else "") + (MEMORY_INSTRUCTIONS + APPROVAL_INSTRUCTIONS if self.memory_mode == 'markdown' else '')
            self.model.context_contract_version = 8 if self.memory_mode == 'markdown' else 7 if self.harness == "prospective" else 4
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
                    from .compact_protocol import CompactProtocol, INSTRUCTIONS as COMPACT_INSTRUCTIONS
                    with self.lock:
                        self.model.protocol_adapter = CompactProtocol(self, job[1])
                    self.model.agent_instructions = COMPACT_INSTRUCTIONS
                    self.model.output_schema = self.model.protocol_adapter.schema
                    self.model.max_output_tokens = 4000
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
                    from .recovery import recover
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
                from .compact_protocol import work_signature
                self.compact_blocked = {'signature':work_signature(self),'reason':str(exc)}
                self.agent_due = None
                self.audit.append('agent','decision.work_blocked',{'error':str(exc),
                    'preserved_previous_effects':True,'existing_dispatcher_enabled':self.enabled},(source,),('agent','user'))
                chinese = response_language(self.audit) == 'zh'
                text = ('助手连续未能生成有效回复，本轮处理已暂停。你可以继续发送任务或问题。' if chinese else
                        'This request has been paused after repeated invalid responses. You can send another task or question.')
                if any(row['status'] in {'active', 'paused'} for row in self.tasks.rows.values()):
                    text += '已登记的任务仍然保留。' if chinese else ' Previously registered tasks have been preserved.'
                self.dialogue(text,source,'assistant')
                return
            self.error = "Three consecutive invalid decisions: " + str(exc)
            self.enabled = False
            self.audit.append("runner", "session.error", {"error": self.error}, (source,))

    def close(self):
        self.stopping.set()
        if self.world.finance:
            self.world.finance.feed.request_refresh.set()
        if hasattr(self, 'finance_thread'):
            self.finance_thread.join(timeout=20)
        if hasattr(self, "thread"):
            self.thread.join(timeout=65)
            if self.thread.is_alive():
                raise RuntimeError("Inference still in flight; workspace remains open")
        if hasattr(self, "model_thread"):
            self.model_thread.join(timeout=65)
            if self.model_thread.is_alive():
                raise RuntimeError("Model still running; cannot close its workspace")
        with self.lock:
            self.world.env.time_manager.pause()
            self.checkpoint()
            self.audit.append("runner", "session.closed", {})
            save_json(self.directory / "status.json", {"status": "closed", "error": self.error})
            save_json(self.directory / "final_world.json", self.world.snapshot())
            calls = [r for r in self.audit.records if r["kind"] == "model.response"]
            save_json(self.directory / "usage.json", {"model_calls": len([r for r in self.audit.records if r["kind"] == "model.request"]),
                "input_tokens": sum(r["data"].get("usage", {}).get("input_tokens", 0) for r in calls),
                "output_tokens": sum(r["data"].get("usage", {}).get("output_tokens", 0) for r in calls), "cost_usd": None})
            self.world.close()
