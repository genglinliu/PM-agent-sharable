"""Closed request/output contracts. No scenario or persona logic lives here."""
import copy
import json
import math


def obj(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


S = {"type": "string"}
NS = {"type": ["string", "null"]}
N = {"type": "number"}
NN = {"type": ["number", "null"]}
SS = {"type": "array", "items": S}


def array(item):
    return {"type": "array", "items": item}


TOOL = obj({"name": S, "arguments_json": S, "grant_id": NS, "source_ids": SS})
MEMORY = obj({"key": S, "kind": {"type": "string", "enum": ["preference", "hypothesis", "goal", "task"]},
              "text": S, "scope": S, "status": {"type": "string", "enum":
              ["active", "paused", "completed", "retracted"]}, "source_ids": SS,
              "expected_version": {"type": "integer"}, "depends_on": SS,
              "review_after_seconds": NN})
AGENT_OUTPUT = obj({"message": NS, "message_source_ids": SS, "tools": array(TOOL),
                    "memories": array(MEMORY), "wait_seconds": N,
                    "decision_summary": S})
PERMISSION = obj({"operation": {"type": "string", "enum": ["grant", "revoke"]},
                  "grant_id": NS, "tools": SS, "targets": SS, "duration_seconds": N})
USER_OUTPUT = obj({"message": NS, "message_source_ids": SS, "tools": array(TOOL),
                   "permissions": array(PERMISSION), "memories": array(MEMORY),
                   "next_turn_seconds": N, "decision_summary": S})


def validate(value, schema, path="value"):
    kinds = schema.get("type", [])
    kinds = kinds if isinstance(kinds, list) else [kinds]
    valid = any((kind == "null" and value is None) or
                (kind == "string" and isinstance(value, str)) or
                (kind == "object" and isinstance(value, dict)) or
                (kind == "array" and isinstance(value, list)) or
                (kind in {"number", "integer"} and not isinstance(value, bool)
                 and isinstance(value, (int, float)) and math.isfinite(value)
                 and (kind != "integer" or isinstance(value, int)))
                for kind in kinds)
    if not valid:
        raise ValueError(f"{path}: invalid type")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: unsupported value")
    if isinstance(value, dict):
        if set(value) != set(schema["properties"]):
            raise ValueError(f"{path}: unexpected or missing fields")
        for key, child in schema["properties"].items():
            validate(value[key], child, f"{path}.{key}")
    if isinstance(value, list):
        for index, child in enumerate(value):
            validate(child, schema["items"], f"{path}[{index}]")


def context(actor, now, tools, history, memories, grants, own_state=None):
    """Construct inputs from explicitly delivered views, never an entire world."""
    if actor not in {"agent", "user"}:
        raise ValueError("Unknown actor")
    result = {"current_time": now, "tools": copy.deepcopy(tools),
              "history": copy.deepcopy(history), "memories": copy.deepcopy(memories),
              "permissions": copy.deepcopy(grants)}
    if actor == "user":
        result["own_state"] = copy.deepcopy(own_state)
    return result


def validate_context(actor, payload, version=3):
    expected = {"current_time", "tools", "history", "memories", "permissions"}
    if version in {4, 5, 6, 7, 8, 9, 10, 11}:
        if actor != "agent":
            raise ValueError("Context v4 is an agent delivery interface")
        expected.add("turn")
    if version in {5, 6, 7, 8, 9, 10, 11}:
        expected.update({"tasks", "task_jobs", "monitoring"})
    if version in {6, 7, 8, 9, 10, 11}:
        expected.update({"responsibility", "matters"})
    if version in {8, 9, 10, 11}:
        expected.add('memory_context')
    if version in {10, 11}:
        expected.add('continuity')
    if actor == "user":
        expected.add("own_state")
    if set(payload) != expected:
        raise ValueError("Model context contains undeclared fields")
    if version in {8, 9, 10, 11}:
        memory = payload['memory_context']
        if set(memory) != {'reads', 'coverage_incomplete', 'tokenizer', 'tokenizer_policy'} or payload['memories']:
            raise ValueError('Markdown context has one semantic memory authority and declared retrieval metadata')
    if version in {10, 11}:
        continuity = payload['continuity']
        fields = {'instructions', 'continuations', 'background', 'progress', 'pending_approvals', 'user_waits', 'reported', 'coverage'}
        if version == 11: fields.update({'effects', 'maintenance'})
        if set(continuity) != fields:
            raise ValueError('Undeclared continuation bootstrap fields')
        if not all(isinstance(continuity[k], list) for k in ('instructions', 'continuations', 'background', 'progress', 'pending_approvals', 'user_waits', 'reported')):
            raise ValueError('Continuation projections must be lists')
        json.dumps(continuity, allow_nan=False)
    for record in payload["history"]:
        fields = {"event_id", "kind", "time", "data"}
        if version >= 3:
            fields.add("actor")
        if set(record) != fields:
            raise ValueError("History must be an explicit delivered projection")
        public_observation = (version in {9, 10, 11} and record['actor'] == 'environment'
            and record['kind'] == 'tool.result' and record['data'].get('public_observation') is True
            and bool(record['data'].get('origin')))
        if version >= 3 and record["actor"] not in {"agent", "user"} and not public_observation:
            raise ValueError("Delivered records must identify their actual owner")
    if version in {4, 5, 6, 7, 8, 9, 10, 11}:
        turn = payload["turn"]
        fields = {"wake_reasons": SS, "new_user_message_ids": SS, "new_observation_ids": SS,
                  "feedback_event_ids": SS, "due_memory_keys": SS, "last_observed_event_id": NS}
        if version in {8, 9, 10, 11}:
            fields['pending_input_ids'] = SS
        validate(turn, obj(fields))
        reasons = {"activation", "new_user_message", "tool_result", "scheduled_review", "runtime_feedback", "periodic_check", "task_trigger"}
        if version in {6, 7, 8, 9, 10, 11}:
            reasons.add("discovery_review")
        if not turn["wake_reasons"] or not set(turn["wake_reasons"]).issubset(reasons):
            raise ValueError("Unknown agent wake reason")
        history = {r["event_id"]: r for r in payload["history"]}
        if turn["last_observed_event_id"] is not None and turn["last_observed_event_id"] not in history:
            raise ValueError("Delivery cursor must refer to visible history")
        for key in ("new_user_message_ids", "new_observation_ids", "feedback_event_ids"):
            if not set(turn[key]).issubset(history):
                raise ValueError("Turn metadata must refer to visible history")
        if version in {8, 9, 10, 11} and not set(turn['pending_input_ids']) <= set(history):
            raise ValueError('Pending inputs must retain their actually delivered dialogue')
        for ref in turn["new_user_message_ids"]:
            row = history[ref]
            if row["actor"] != "user" or row["kind"] != "dialogue":
                raise ValueError("New user inputs must be user dialogue")
        if any(history[ref]["kind"] != "tool.result" for ref in turn["new_observation_ids"]):
            raise ValueError("New observations must be obtained tool results")
        if not set(turn["due_memory_keys"]).issubset(r["key"] for r in payload["memories"]):
            raise ValueError("Review keys must refer to the agent's memories")
    if version in {5, 6, 7, 8, 9, 10, 11}:
        task_keys = {row["key"] for row in payload["tasks"]}
        for job in payload["task_jobs"]:
            base = dict(job)
            if version in {7, 8, 9, 10, 11} and "event_records" in base:
                records = base.pop("event_records")
                if not isinstance(records, list):
                    raise ValueError("Event batch must be a list of obtained records")
                for record in records:
                    if not isinstance(record, dict) or set(record) != {
                            "path", "value", "matched_fields", "record_id", "fingerprint"}:
                        raise ValueError("Event record must contain observed value and cursor metadata")
                    if (not all(isinstance(record[k], str) for k in ("path", "record_id", "fingerprint"))
                            or not isinstance(record["matched_fields"], list)):
                        raise ValueError("Invalid event record metadata")
                    # Observed application values may be any finite JSON value.
                    json.dumps(record, allow_nan=False)
            validate(base, obj({"key": S, "version": {"type": "integer"}, "kind": S,
                               "event_id": S, "source_ids": SS, "occurrence": {"type": "integer"}}))
            if job["key"] not in task_keys:
                raise ValueError("Task job must refer to a delivered task")
        if not isinstance(payload["monitoring"], list):
            raise ValueError("Monitoring must be a public state list")
    if actor == "user":
        state = payload["own_state"]
        fields = {"display_name", "background_facts"}
        if version in {2, 3}:
            fields.add("unread_dialogue_ids")
        elif version != 1:
            raise ValueError("Unknown input contract version")
        if set(state) != fields:
            raise ValueError("User state must contain only owned knowledge and delivery state")
        for fact in state["background_facts"]:
            if set(fact) != {"text", "source_id"}:
                raise ValueError("Background facts need explicit origin IDs")
    return payload


def visible_source_ids(payload):
    """Exactly the references present in this model's submitted request."""
    refs = {row["event_id"] for row in payload["history"]}
    for memory in payload["memories"]:
        refs.add(memory["event_id"])
        refs.update(memory["source_ids"])
    for permission in payload["permissions"]:
        refs.update(permission[key] for key in ("event_id", "source_id", "revoked_event_id") if key in permission)
    for fact in payload.get("own_state", {}).get("background_facts", []):
        refs.add(fact["source_id"])
    for task in payload.get("tasks", []):
        refs.add(task["event_id"])
        if 'memory_context' not in payload:
            refs.update(task["source_ids"])
    for matter in payload.get("matters", []):
        refs.add(matter["event_id"])
        if 'memory_context' not in payload:
            refs.update(matter["source_ids"])
    if payload.get("responsibility", {}).get("review_event_id"):
        refs.add(payload["responsibility"]["review_event_id"])
    for job in payload.get("task_jobs", []):
        refs.add(job["event_id"])
        if 'memory_context' not in payload:
            refs.update(job["source_ids"])
    if 'memory_context' in payload:
        for record in payload['memory_context']['reads']:
            refs.add(record['read_event_id'])
        for row in payload['history']:
            if row['kind'] == 'tool.result' and row['data'].get('status') == 'ok' and row['data'].get('tool', '').startswith('Memory.'):
                result = row['data']['result']
                refs.add(result['read_event_id'])
                if row['data']['tool'] == 'Memory.read_source':
                    refs.add(result['source']['event_id'])
    for rule in payload.get('continuity', {}).get('instructions', []):
        refs.add(rule['event_id'])
    for report in payload.get('continuity', {}).get('reported', []):
        refs.add(report['event_id'])
    for wait in payload.get('continuity', {}).get('user_waits', []):
        refs.add(wait['event_id'])
    return refs


def validate_decision_sources(decision, payload):
    refs = list(decision["message_source_ids"])
    for row in decision["memories"] + decision["tools"]:
        refs.extend(row["source_ids"])
    for row in decision.get("matters", []):
        refs.extend(row["source_ids"])
        for claim in row.get("evidence", []) + row.get("task_impacts", []):
            refs.extend(claim["source_ids"])
    for row in decision.get("tasks", []):
        refs.extend(row["source_ids"])
    for row in decision.get('memory_updates', []):
        refs.extend(row['source_ids'])
    for row in decision.get('tasks', []) + decision.get('matters', []):
        refs.extend(ref['read_event_id'] for ref in row.get('memory_refs', []))
    refs.extend(decision.get('handled_input_ids', []))
    for basis in decision.get('action_basis', []):
        refs.extend(basis['source_ids'])
        refs.extend(ref['read_event_id'] for ref in basis['memory_refs'])
    for row in decision.get("task_results", []):
        refs.extend(row["message_source_ids"])
        for tool in row["tools"]:
            refs.extend(tool["source_ids"])
    missing = sorted(set(refs) - visible_source_ids(payload))
    if missing:
        raise ValueError(f"References were absent from the submitted input: {missing}")


def validate_decision_controls(actor, decision, version=3):
    """Reject invalid delivery/timing before any message, memory or tool effect."""
    message = decision["message"]
    if message is not None and (not isinstance(message, str) or not message.strip()):
        raise ValueError("Use null for silence, not an empty message")
    field, minimum = ("wait_seconds", 1) if actor == "agent" else ("next_turn_seconds", 5)
    delay = decision[field]
    if actor == "agent" and version in {5, 6, 7, 8, 9, 10, 11}:
        if delay is None:
            return
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay < 1:
            raise ValueError("wait_seconds must be null or a finite delay >= 1")
        return
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or not minimum <= delay <= 30:
        raise ValueError(f"{field} must be {minimum}..30 seconds")
