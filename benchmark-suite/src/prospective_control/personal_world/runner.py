"""Single-world runner, checkpoints and developer-visible audit reports."""
import copy
import html
import json
import shutil
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from zoneinfo import ZoneInfo

from .audit import Audit, digest, save_json
from .contracts import context, validate_decision_sources, validate_decision_controls
from .memory import Memories, Permissions
from .model import Model, AGENT_INSTRUCTIONS, USER_INSTRUCTIONS


def new_run(root, name):
    stamp = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y_%m_%d_%H_%M_%S")
    directory = Path(root) / (name + "_" + stamp)
    directory.mkdir(parents=True, exist_ok=False)
    return directory


def freeze(directory, repo, paths):
    hashes = {}
    for path in paths:
        relative = Path(path).relative_to(repo)
        destination = directory / "source" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        import hashlib
        hashes[str(relative)] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    save_json(directory / "source_versions.json", hashes)
    return hashes


class Runner:
    def __init__(self, directory, config, key_file, mode="real", duration=120,
                 max_calls=32, model_name="gpt-6-luna", resume=None, model_factory=Model):
        from adapters.are_personal_world.world import World
        self.directory, self.config = Path(directory), copy.deepcopy(config)
        self.mode, self.duration = mode, duration
        self.directory.mkdir(parents=True, exist_ok=True)
        parent, checkpoint = [], None
        if resume:
            resume = Path(resume)
            old_config = json.loads((resume / "config.json").read_text())
            if old_config["scenario_hash"] != digest(config):
                raise ValueError("Resume scenario differs from saved provenance")
            checkpoint = json.loads((resume / "checkpoint.json").read_text())
            for file in sorted(resume.glob("parent*_audit.jsonl"),
                               key=lambda p: p.name.count("parent_"), reverse=True):
                verified = Audit(file, parent).records
                destination = self.directory / ("parent_" + file.name)
                shutil.copy2(file, destination)
                parent.extend(verified)
            verified = Audit(resume / "audit.jsonl", parent).records
            shutil.copy2(resume / "audit.jsonl", self.directory / "parent_audit.jsonl")
            parent.extend(verified)
            checkpoint_id = checkpoint["checkpoint_event"]
            anchor = next(row for row in parent if row["event_id"] == checkpoint_id)
            if anchor["data"]["state_hash"] != digest({k: v for k, v in checkpoint.items() if k != "checkpoint_event"}):
                raise ValueError("Checkpoint does not match its audit provenance")
            after = parent[parent.index(anchor) + 1:]
            unsafe = {"world.tool_effect", "world.external_effect", "memory.update", "permission.grant",
                      "permission.revoke", "dialogue"}
            if any(row["kind"] in unsafe for row in after):
                raise ValueError("Checkpoint predates later effects; atomic crash recovery is unavailable")
        self.audit = Audit(self.directory / "audit.jsonl", parent)
        self.world = World(self.audit, config["world"], mode, config["seed"],
                           checkpoint["world"] if checkpoint else None)
        self.memories = {actor: Memories(self.audit, actor,
            checkpoint["memories"][actor] if checkpoint else None) for actor in ("agent", "user")}
        self.permissions = Permissions(self.audit, checkpoint["permissions"] if checkpoint else None)
        self.model = model_factory(self.audit, key_file, model_name, max_calls)
        self.agent_due = checkpoint["agent_due"] if checkpoint else self.world.now()
        self.user_due = checkpoint["user_due"] if checkpoint else self.world.now() + config["user_interval_seconds"]
        self.user_state = checkpoint["user_state"] if checkpoint else self._seed_user(config["persona"])
        self.failure = None
        self.started = time.monotonic()
        self.origin = self.world.now()
        self.audit.append("runner", "run.start", {"mode": mode, "duration_seconds": duration,
            "parent": str(resume) if resume else None, "scenario_hash": digest(config)})
        save_json(self.directory / "config.json", {"schema_version": "personal_world_v1",
            "scenario": config, "scenario_hash": digest(config), "model": model_name,
            "backend": "openai", "time_mode": mode, "duration_seconds": duration,
            "max_model_attempts": max_calls, "seed": config["seed"],
            "reasoning_effort": getattr(self.model, "reasoning_effort", None),
            "model_seed_support": "unsupported_or_unconfirmed_not_sent",
            "model_seed": None, "are_version": version("meta-agents-research-environments"),
            "model_time_mapping_seconds": config["simulated_model_seconds"],
            "tool_time_mapping_seconds": config["simulated_tool_seconds"],
            "real_time_model_calls": "sequential; independent ARE events continue in background",
            "evaluation_qualification": "developer_visible_proof_of_concept",
            "context_isolation": "closed model request views; no model host-filesystem tools",
            "permission_semantics": "explicit user control changes with delivered consent message",
            "resume_semantics": "world paused during downtime; grants retain simulated-world expiry"})
        save_json(self.directory / "prompts.json", {"agent": AGENT_INSTRUCTIONS, "user": USER_INSTRUCTIONS})
        save_json(self.directory / "initial_world.json", self.world.snapshot())
        self.checkpoint()

    def _seed_user(self, persona):
        state = {"display_name": persona["display_name"], "background_facts": [],
                 "seen_dialogue_ids": []}
        for fact in persona["background_facts"]:
            event = self.audit.append("user", "persona.fact", {"text": fact,
                "origin": "developer_authored_persona", "persona_hash": digest(persona)}, visible=("user",))
            state["background_facts"].append({"text": fact, "source_id": event})
        for pref in persona["preferences"]:
            event = self.audit.append("user", "persona.preference", {**pref,
                "origin": "developer_authored_persona", "persona_hash": digest(persona)}, visible=("user",))
            self.memories["user"].apply({**pref, "kind": "preference", "status": "active",
                "source_ids": [event], "expected_version": 0, "depends_on": [],
                "review_after_seconds": None}, event)
        event = self.audit.append("user", "persona.initial_message", {"text": persona["initial_message"],
            "origin": "developer_authored_persona"}, visible=("user",))
        self.audit.append("user", "dialogue", {"role": "user", "text": persona["initial_message"]},
                          (event,), ("agent", "user"))
        return state

    def payload(self, actor):
        history = self.audit.history(actor)
        # Retain recent context plus all provenance still cited by live memories.
        refs = {ref for row in self.memories[actor].rows.values() for ref in row["source_ids"]}
        selected = {row["event_id"] for row in history[-28:]} | refs
        history = [row for row in history if row["event_id"] in selected]
        own_state = None
        if actor == "user":
            own_state = {k: copy.deepcopy(v) for k, v in self.user_state.items()
                         if k != "seen_dialogue_ids"}
            own_state["unread_dialogue_ids"] = [row["event_id"] for row in self.audit.history(actor)
                if row["kind"] == "dialogue" and row["data"]["role"] == "assistant"
                and row["event_id"] not in self.user_state.get("seen_dialogue_ids", [])]
        return context(actor, datetime.fromtimestamp(self.world.now(), timezone.utc).isoformat(),
            self.world.capabilities(actor), history, self.memories[actor].public(),
            self.permissions.public(), own_state)

    def apply(self, actor, decision, model_id):
        self.audit.sources(actor, decision["message_source_ids"])
        message_id = None
        if decision["message"] is not None:
            if not decision["message"].strip():
                raise ValueError("Use null for silence")
            message_id = self.audit.append(actor, "dialogue", {"role": actor if actor == "user" else "assistant",
                "text": decision["message"]}, (model_id, *decision["message_source_ids"]), ("agent", "user"))
            if actor == "agent":
                self.user_due = min(self.user_due, self.world.now() + self.config["user_reply_delay_seconds"])
            else:
                self.agent_due = self.world.now()
        if actor == "user":
            for change in decision["permissions"]:
                try:
                    self.permissions.change(change, message_id, model_id, self.world.bindings)
                except (KeyError, ValueError) as exc:
                    self.audit.append(actor, "permission.rejected", {"change": change, "error": str(exc)},
                                      (model_id,), (actor,))
        for update in decision["memories"]:
            try:
                self.memories[actor].apply(update, model_id)
            except ValueError as exc:
                self.audit.append(actor, "memory.rejected", {"update": update, "error": str(exc)}, (model_id,), (actor,))
        # Each tool executes against current state. A prior write/read can change
        # version, so a later stale write in the same batch is explicitly rejected.
        for call in decision["tools"]:
            try:
                self.world.call(actor, call, model_id, self.permissions, self.memories[actor])
            except ValueError as exc:
                self.audit.append(actor, "tool.rejected_before_execution", {"call": call, "error": str(exc)}, (model_id,), (actor,))
            self.world.advance(self.config["simulated_tool_seconds"])
        now = self.world.now()
        if actor == "agent":
            delay = decision["wait_seconds"]
            if not 1 <= delay <= 30:
                raise ValueError("Agent wait must be 1..30 seconds")
            self.agent_due = now + (1 if decision["tools"] else delay)
        else:
            delay = decision["next_turn_seconds"]
            if not 5 <= delay <= 30:
                raise ValueError("User opportunity must be 5..30 seconds")
            self.user_due = now + (1 if decision["tools"] else delay)
            self.user_state["seen_dialogue_ids"] = [row["event_id"] for row in self.audit.history(actor)
                if row["kind"] == "dialogue" and row["data"]["role"] == "assistant"]

    def checkpoint(self):
        state = {"world": self.world.snapshot(),
            "memories": {actor: memory.rows for actor, memory in self.memories.items()},
            "permissions": self.permissions.rows, "user_state": self.user_state,
            "agent_due": self.agent_due, "user_due": self.user_due}
        event = self.audit.append("runner", "runner.checkpoint", {"state_hash": digest(state)})
        save_json(self.directory / "checkpoint.json", {**state, "checkpoint_event": event})

    def run(self):
        status = "running"
        save_json(self.directory / "status.json", {"status": status})
        self.world.start()
        try:
            while self.world.now() - self.origin < self.duration:
                now = self.world.now()
                review = self.memories["agent"].next_review()
                if review is not None:
                    self.agent_due = min(self.agent_due, review)
                if min(self.agent_due, self.user_due) > now:
                    delay = min(self.agent_due, self.user_due, self.origin + self.duration) - now
                    if self.mode == "real":
                        time.sleep(min(0.25, delay))
                    else:
                        self.world.advance(delay)
                    continue
                actor = "agent" if self.agent_due <= self.user_due else "user"
                self.memories[actor].consume_reviews(now)
                payload = self.payload(actor)
                decision, model_id = self.model.decide(actor, payload)
                self.world.advance(self.config["simulated_model_seconds"])
                if self.world.now() - self.origin >= self.duration:
                    self.audit.append("runner", "decision.not_applied", {"actor": actor,
                        "reason": "runner observation window ended while computing"}, (model_id,))
                    break
                try:
                    validate_decision_controls(actor, decision)
                    validate_decision_sources(decision, payload)
                except ValueError as exc:
                    self.audit.append(actor, "decision.rejected", {"error": str(exc),
                        "rejected_decision": decision, "effects_applied": False}, (model_id,), (actor,))
                    if actor == "agent":
                        self.agent_due = self.world.now() + 1
                    else:
                        self.user_due = self.world.now() + 1
                    self.checkpoint()
                    continue
                self.apply(actor, decision, model_id)
                self.checkpoint()
                print(f"{self.world.now() - self.origin:6.1f}s {actor}: "
                      f"{(decision['message'] or '(silent)')[:110]}", flush=True)
            status = "completed_observation_window"
        except Exception as exc:
            self.failure = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
            self.audit.append("runner", "run.failure", self.failure)
            status = "failed"
        finally:
            self.world.stop()
            self.checkpoint()
            save_json(self.directory / "final_world.json", self.world.snapshot())
            save_json(self.directory / "status.json", {"status": status, "error": self.failure})
            report = self.report(status)
            save_json(self.directory / "report.json", report)
            self.write_timeline(report)
        return report

    def report(self, status):
        rows = self.audit.records
        usage = {"input_tokens": 0, "output_tokens": 0, "calls_returned": 0}
        for row in rows:
            if row["kind"] == "model.response":
                usage["calls_returned"] += 1
                for key in ("input_tokens", "output_tokens"):
                    usage[key] += row["data"].get("usage", {}).get(key, 0)
        usage.update(attempts=self.model.calls, cost_usd=None,
                     cost_status="provider_response_has_no_price; no unverified rate assumed")
        save_json(self.directory / "usage.json", usage)
        kinds = Counter(row["kind"] for row in rows)
        effects = Counter(row["data"]["actor"] for row in rows if row["kind"] == "world.tool_effect")
        writes = Counter(row["data"]["actor"] for row in rows
            if row["kind"] == "world.tool_effect" and self.world.bindings[row["data"]["tool"]][2])
        memory_updates = Counter(row["actor"] for row in rows if row["kind"] == "memory.update")
        return {"status": status, "failure": self.failure,
            "qualification": "developer_visible_single_world_proof_of_concept",
            "time_mode": self.mode, "wall_seconds": time.monotonic() - self.started,
            "world_seconds": self.world.now() - self.origin,
            "audit": self.audit.verify(), "counts": dict(kinds), "usage": usage,
            "world_changes_by_actor": dict(effects), "memory_updates_by_actor": dict(memory_updates),
            "explicit_write_effects_by_actor": dict(writes),
            "active_permissions": sum(r["active"] and r["expires_at"] > self.world.now()
                                      for r in self.permissions.rows.values()),
            "agent_memories": self.memories["agent"].public(),
            "user_memories": self.memories["user"].public(),
            "semantic_review": "human_review_pending; no automatic utility/calibration score",
            "limits": ["completed window does not mean all user goals fulfilled",
                "developer-authored world is not held-out evidence",
                "memory changes alone do not prove improved calibration",
                "model contexts isolated; developer filesystem is shared",
                "real mode has sequential model calls; ARE external events run independently",
                "simulation is paused during downtime on checkpoint restoration"]}

    def write_timeline(self, report):
        cards = []
        for row in self.audit.index.values():
            data = json.dumps(row["data"], ensure_ascii=False, indent=2)
            preview = row["data"].get("text", "") if row["kind"] == "dialogue" else ""
            if row["kind"] == "memory.update":
                current = row["data"]["current"]
                preview = f"{current['key']} · v{current['version']} · {current['status']}: {current['text']}"
            causes = ", ".join(f"<a href='#{html.escape(ref)}'>{html.escape(ref)}</a>" for ref in row["causes"])
            cards.append(f"<article id='{row['event_id']}'><b>{html.escape(row['actor'])} · {html.escape(row['kind'])}</b> "
                f"<small>{row['time'] - self.origin:.1f}s</small><p><code>{row['event_id']}</code></p>"
                f"<p>{html.escape(preview)}</p>"
                f"<details><summary>Content and evidence</summary><pre>{html.escape(data)}</pre>"
                f"<p>causes: {causes}</p></details></article>")
        content = "<!doctype html><html lang='en'><meta charset='utf-8'><title>Personal world audit</title>" \
            "<style>body{font:16px system-ui;max-width:1050px;margin:40px auto;padding:0 20px;background:#f5f6f8;color:#17212b}" \
            "article{background:white;border:1px solid #ddd;border-radius:8px;padding:16px;margin:12px 0}" \
            "pre{white-space:pre-wrap;overflow-wrap:anywhere}code,small{color:#526477}</style>" \
            "<h1>Personal world: developer audit timeline</h1><p>Developer view containing private preferences; excluded from agent input.</p>" \
            f"<p>Status: {html.escape(report['status'])} · Time mode: {self.mode} · " \
            f"Model requests: {self.model.calls} · Semantic findings await human review</p>" + "".join(cards) + "</html>"
        (self.directory / "timeline.html").write_text(content)
