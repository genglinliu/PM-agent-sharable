"""Persistent workspace-wide resource accounting, outside model input.

Reserve and checkpoint *before* executing a request; settle against the raw
provider usage afterwards. Calls and queries are attempts, including failures.
Unknown usage consumes its complete token reservation. Unsettled reservations
survive restarts; neither wall days nor simulated time refill lifetime limits.

A token reservation is a caller-supplied conservative envelope, not a provider
billing guarantee. Actual usage above it is retained and blocks subsequent work
when the total ceiling is reached. A configured USD ceiling rejects unpriced
requests: callers must supply a verified conservative per-request USD bound.
"""
import copy
import math
import threading
import uuid

from prospective_control.personal_world.audit import canonical

DEFAULTS = {"max_model_calls": 10000, "max_queries": 100000,
            "max_tokens": 20000000, "max_cost_usd": None}
CATEGORIES = ("explicit", "discovery", "character")


def _number(value, *, integer=False, positive=False):
    if (isinstance(value, bool) or not isinstance(value, int if integer else (int, float))
            or not math.isfinite(value) or value < (1 if positive else 0)):
        raise ValueError("Resource values must be finite nonnegative numbers" +
                         (" (positive integers required)" if integer and positive else ""))
    return value


def _tokens(usage):
    if usage is None:
        return None
    if not isinstance(usage, dict):
        raise ValueError("Model usage must be an object")
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        if key in usage:
            _number(usage[key], integer=True)
    values = ([usage["total_tokens"]] if "total_tokens" in usage else [])
    if {"input_tokens", "output_tokens"} <= set(usage):
        values.append(usage["input_tokens"] + usage["output_tokens"])
    return max(values) if values else None


def request_token_reserve(payload, instructions="", schema=None, max_output_tokens=0):
    """Conservative UTF-8 text envelope plus output cap and protocol allowance.

    This deliberately exceeds ordinary text token counts. Provider-side overhead
    is not observable in advance; raw usage remains authoritative at settlement.
    """
    _number(max_output_tokens, integer=True)
    return len(canonical({"input": payload, "instructions": instructions,
                          "schema": schema}).encode("utf-8")) + max_output_tokens + 2048


def _empty():
    return {"model_calls": 0, "queries": 0, "tokens": 0, "cost_usd": 0.0}


def recover_model_resources(audit, saved, events):
    """Restore generation accounting without retrying or applying a decision.

    A saved outstanding reservation keeps its full envelope. Settlements already
    in the journal replace it. Legacy requests without a matching reservation
    are charged conservatively, including unknown cost, rather than forgiven.
    """
    if saved is None:
        # Legacy workspaces are migrated by Resources.__init__ from raw events.
        return None
    state = copy.deepcopy(saved)
    for event in events:
        if event['kind'] in {'resource.reserved', 'resource.settled'}:
            row = copy.deepcopy(event['data']['reservation'])
            row['event_id'] = event['event_id']
            state['reservations'][row['id']] = row

    requests = {e['event_id'] for e in events if e['kind'] == 'model.request'}
    outstanding = {}
    for event in audit.index.values():
        kind, actor = event['kind'], event['actor']
        if kind == 'resource.reserved' and event['data']['reservation']['kind'] == 'model':
            outstanding[actor] = event['data']['reservation']['id']
        elif kind == 'model.request':
            reservation = outstanding.pop(actor, None)
            if event['event_id'] not in requests or reservation in state['reservations']:
                continue
            body = event['data']
            category = ('character' if actor.startswith('character:') else
                'discovery' if body.get('input', {}).get('responsibility', {}).get('review_due') else 'explicit')
            totals = state['baseline']['by_category'][category]
            totals['model_calls'] += 1
            totals['tokens'] += request_token_reserve(body.get('input'), body.get('instructions', ''),
                body.get('schema'), body.get('max_output_tokens', 8000))
            state['baseline']['unknown_usage_calls'] += 1
            state['baseline']['unknown_cost_calls'] += 1
        elif kind == 'resource.settled':
            if outstanding.get(actor) == event['data']['reservation']['id']:
                outstanding.pop(actor)
    return state


class Resources:
    def __init__(self, audit, saved=None, config=None):
        self.audit, self.lock = audit, threading.RLock()
        if saved is not None and not isinstance(saved, dict):
            raise ValueError("Resource checkpoint must be an object")
        if config is not None and not isinstance(config, dict):
            raise ValueError("Resource configuration must be an object")
        prior_policy = (saved or {}).get("policy", {})
        if saved is None:
            previous = [r for r in audit.index.values() if r["kind"] == "resource.configuration"]
            if previous:
                prior_policy = previous[-1]["data"]["policy"]
        self.policy = {**DEFAULTS, **prior_policy, **(config or {})}
        if set(self.policy) != set(DEFAULTS):
            raise ValueError("Unknown resource limit")
        for key in ("max_model_calls", "max_queries", "max_tokens"):
            _number(self.policy[key], integer=True, positive=True)
        if self.policy["max_cost_usd"] is not None:
            _number(self.policy["max_cost_usd"])
        self.baseline = {"by_category": {c: _empty() for c in CATEGORIES},
                         "unknown_usage_calls": 0, "unknown_cost_calls": 0}
        self.reservations, self.blocked_reason = {}, None
        if saved is not None:
            if not isinstance(saved, dict) or saved.get("schema_version") != 1:
                raise ValueError("Unsupported resource checkpoint")
            self.baseline = copy.deepcopy(saved["baseline"])
            self.reservations = copy.deepcopy(saved["reservations"])
        else:
            self._restore_or_migrate()
        self._validate_saved()
        self.audit.append("runner", "resource.configuration", {"schema_version": 1,
            "policy": self.policy, "scope": "persistent_workspace_lifetime",
            "unknown_usage_policy": "retain_reserved_upper_bound",
            "usd_policy": "require_per_request_cost_bound_when_limited"})

    def _validate_saved(self):
        try:
            if set(self.baseline["by_category"]) != set(CATEGORIES):
                raise ValueError("Invalid resource categories")
            for totals in self.baseline["by_category"].values():
                if set(totals) != set(_empty()):
                    raise ValueError("Invalid resource totals")
                for key, value in totals.items():
                    _number(value, integer=key != "cost_usd")
            for key in ("unknown_usage_calls", "unknown_cost_calls"):
                _number(self.baseline[key], integer=True)
            for key, row in self.reservations.items():
                if (row["id"] != key or row["kind"] not in {"model", "query"}
                        or row["category"] not in CATEGORIES or row["status"] not in {"reserved", "settled"}
                        or row["event_id"] not in self.audit.index):
                    raise ValueError("Invalid resource reservation")
                _number(row["max_tokens"], integer=True, positive=row["kind"] == "model")
                if row["kind"] == "query" and (row["max_tokens"] or row["max_cost_usd"] is not None):
                    raise ValueError("Invalid query resource reservation")
                if row["max_cost_usd"] is not None:
                    _number(row["max_cost_usd"])
                if row["status"] == "settled":
                    _number(row["charged_tokens"], integer=True)
                    _number(row["charged_cost_usd"])
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid resource checkpoint") from exc

    def _restore_or_migrate(self):
        rows = list(self.audit.index.values())
        ledger = [r for r in rows if r["kind"] in {
            "resource.migrated", "resource.reserved", "resource.settled"}]
        if ledger:
            for row in ledger:
                data = row["data"]
                if row["kind"] == "resource.migrated":
                    self.baseline = copy.deepcopy(data["baseline"])
                else:
                    value = copy.deepcopy(data["reservation"])
                    value["event_id"] = row["event_id"]
                    self.reservations[value["id"]] = value
            return
        requests = [r for r in rows if r["kind"] == "model.request"]
        responses_by_request = {}
        for row in rows:
            if row["kind"] == "model.response":
                for cause in row["causes"]:
                    responses_by_request.setdefault(cause, []).append(row)
        sources = []
        for request in requests:
            actor, body = request["actor"], request["data"]
            category = ("character" if actor.startswith("character:") else
                        "discovery" if body.get("input", {}).get("responsibility", {}).get("review_due")
                        else "explicit")
            totals = self.baseline["by_category"][category]
            totals["model_calls"] += 1
            responses = responses_by_request.get(request["event_id"], [])
            known = [_tokens(r["data"].get("usage")) for r in responses]
            if known and all(value is not None for value in known):
                totals["tokens"] += sum(known)
            else:
                totals["tokens"] += request_token_reserve(body.get("input"), body.get("instructions", ""),
                    body.get("schema"), body.get("max_output_tokens", 8000))
                self.baseline["unknown_usage_calls"] += 1
            costs = [r["data"].get("cost_usd") for r in responses]
            if costs and all(cost is not None for cost in costs):
                totals["cost_usd"] += sum(_number(cost) for cost in costs)
            else:
                self.baseline["unknown_cost_calls"] += 1
            sources.extend([request["event_id"], *(r["event_id"] for r in responses)])
        for row in rows:
            # Historical tool calls lack capability/write metadata. Charging all
            # nonhuman attempts is conservative and explicitly disclosed.
            if row["kind"] == "tool.call" and (row["actor"] == "agent" or row["actor"].startswith("character:")):
                category = "character" if row["actor"].startswith("character:") else "explicit"
                self.baseline["by_category"][category]["queries"] += 1
                sources.append(row["event_id"])
        if sources:
            self.audit.append("runner", "resource.migrated", {"baseline": self.baseline,
                "source_ids": sources, "legacy_query_policy": "all_nonhuman_tool_attempts_conservative",
                "unknown_tokens_policy": "serialized_request_envelope",
                "unknown_cost_policy": "cannot_assert_lifetime_usd_ceiling"}, tuple(sources))

    def _totals(self):
        used, reserved = _empty(), {"tokens": 0, "cost_usd": 0.0}
        by_category = copy.deepcopy(self.baseline["by_category"])
        unknown_usage = self.baseline["unknown_usage_calls"]
        unknown_cost = self.baseline["unknown_cost_calls"]
        pending, overruns = 0, 0
        for row in self.reservations.values():
            totals = by_category[row["category"]]
            totals["model_calls" if row["kind"] == "model" else "queries"] += 1
            if row["status"] == "reserved":
                pending += 1
                reserved["tokens"] += row["max_tokens"]
                reserved["cost_usd"] += row["max_cost_usd"] or 0
            else:
                totals["tokens"] += row["charged_tokens"]
                totals["cost_usd"] += row["charged_cost_usd"]
                unknown_usage += row["kind"] == "model" and row["actual_tokens"] is None
                unknown_cost += row["kind"] == "model" and row["actual_cost_usd"] is None
                overruns += row["overrun"]
        for totals in by_category.values():
            for key, value in totals.items():
                used[key] += value
        return used, reserved, by_category, unknown_usage, unknown_cost, pending, overruns

    def _unpriced_calls(self):
        return self.baseline["unknown_cost_calls"] + sum(
            row["kind"] == "model" and row["max_cost_usd"] is None and
            (row["status"] == "reserved" or row["actual_cost_usd"] is None)
            for row in self.reservations.values())

    def reserve(self, kind, category, actor, cause, source_ids=(), max_tokens=0, max_cost_usd=None):
        with self.lock:
            if kind not in {"model", "query"} or category not in CATEGORIES or not isinstance(actor, str) or not actor:
                raise ValueError("Invalid resource kind, category or actor")
            _number(max_tokens, integer=True, positive=kind == "model")
            if kind == "query" and (max_tokens or max_cost_usd is not None):
                raise ValueError("Queries cannot reserve model token or cost usage")
            if max_cost_usd is not None:
                _number(max_cost_usd)
            if not isinstance(source_ids, (list, tuple)) or any(not isinstance(ref, str) for ref in source_ids):
                raise ValueError("Resource sources must be event IDs")
            causes = tuple(dict.fromkeys((cause, *source_ids)))
            if any(ref not in self.audit.index for ref in causes):
                raise ValueError("Resource cause/source is missing")
            used, held, _, _, unknown_cost, _, _ = self._totals()
            reason = None
            if used["model_calls"] >= self.policy["max_model_calls"] and kind == "model":
                reason = "model_calls_exhausted"
            elif used["queries"] >= self.policy["max_queries"] and kind == "query":
                reason = "queries_exhausted"
            elif kind == "model" and used["tokens"] + held["tokens"] + max_tokens > self.policy["max_tokens"]:
                reason = "tokens_exhausted"
            elif kind == "model" and self.policy["max_cost_usd"] is not None:
                if max_cost_usd is None or self._unpriced_calls():
                    reason = "unknown_price_with_usd_limit"
                elif used["cost_usd"] + held["cost_usd"] + max_cost_usd > self.policy["max_cost_usd"]:
                    reason = "cost_usd_exhausted"
            if reason:
                self.blocked_reason = reason
                self.audit.append(actor, "resource.blocked", {"kind": kind, "category": category,
                    "reason": reason, "source_ids": list(source_ids), "policy": self.policy,
                    "requested_tokens": max_tokens, "requested_cost_usd": max_cost_usd}, causes)
                raise PermissionError("Workspace resource limit: " + reason)
            row = {"id": uuid.uuid4().hex, "kind": kind, "category": category, "actor": actor,
                   "source_ids": list(source_ids), "cause": cause, "max_tokens": max_tokens,
                   "max_cost_usd": max_cost_usd, "status": "reserved"}
            event = self.audit.append(actor, "resource.reserved", {"reservation": row}, causes)
            row["event_id"] = event
            self.reservations[row["id"]] = row
            self.blocked_reason = None
            return row["id"]

    def settle(self, reservation, usage=None, cost_usd=None, error=None, cause=None):
        with self.lock:
            row = self.reservations[reservation]
            tokens = _tokens(usage)
            if cost_usd is not None:
                _number(cost_usd)
            if row["kind"] == "query" and (usage is not None or cost_usd is not None):
                raise ValueError("Queries have no model usage")
            result = {"usage": copy.deepcopy(usage), "actual_tokens": tokens, "actual_cost_usd": cost_usd,
                      "error": str(error) if error is not None else None}
            canonical(result)
            if row["status"] == "settled":
                if any(row[key] != value for key, value in result.items()):
                    raise ValueError("Resource reservation already settled with different usage")
                return row["event_id"]
            final = {**row, **result, "status": "settled",
                     "charged_tokens": tokens if tokens is not None else row["max_tokens"],
                     "charged_cost_usd": cost_usd if cost_usd is not None else row["max_cost_usd"] or 0}
            final["overrun"] = (final["charged_tokens"] > row["max_tokens"] or
                row["max_cost_usd"] is not None and final["charged_cost_usd"] > row["max_cost_usd"])
            causes = tuple(dict.fromkeys([row["event_id"], *([cause] if cause else [])]))
            event = self.audit.append(row["actor"], "resource.settled", {"reservation": final}, causes)
            final["event_id"] = event
            self.reservations[reservation] = final
            self.blocked_reason = None
            return event

    def snapshot(self):
        with self.lock:
            return {"schema_version": 1, "policy": copy.deepcopy(self.policy),
                    "baseline": copy.deepcopy(self.baseline), "reservations": copy.deepcopy(self.reservations)}

    def view(self):
        with self.lock:
            used, held, categories, unknown_usage, unknown_cost, pending, overruns = self._totals()
            reason = self.blocked_reason
            for field in ("model_calls", "queries", "tokens", "cost_usd"):
                ceiling = self.policy["max_" + field]
                if ceiling is not None and used[field] + held.get(field, 0) >= ceiling:
                    reason = reason or field + "_exhausted"
            if self.policy["max_cost_usd"] is not None and self._unpriced_calls():
                reason = reason or "unknown_price_with_usd_limit"
            return {"policy": copy.deepcopy(self.policy), "used": used, "reserved": held,
                    "by_category": categories, "blocked_reason": reason, "pending_reservations": pending,
                    "unknown_usage_calls": unknown_usage, "unknown_cost_calls": unknown_cost,
                    "unpriced_calls": self._unpriced_calls(),
                    "cost_basis": "actual_or_reserved_upper_bound; unpriced_calls_have_unknown_cost",
                    "usage_complete": unknown_usage == 0 and pending == 0,
                    "cost_complete": unknown_cost == 0 and pending == 0,
                    "reservation_overruns": overruns, "scope": "persistent_workspace_lifetime"}
