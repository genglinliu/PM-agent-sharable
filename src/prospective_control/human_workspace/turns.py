"""Delivery progress, not semantic task completion or hidden world triggers."""


class AgentTurns:
    def __init__(self, audit, session_event, saved=None):
        self.audit = audit
        self.activation = False
        self.rejections = saved.get("rejections", 0) if saved else 0
        self.cursor = saved.get("cursor") if saved else self._legacy_cursor()
        self.pending = list((saved or {}).get('pending_input_ids', []))
        self.control_receipts = dict((saved or {}).get('control_receipts', {}))
        self.event = audit.append("runner", "agent.turn_state_restored", {
            "cursor": self.cursor, "rejections": self.rejections,
            "origin": "checkpoint" if saved else "legacy_applied_request"}, (session_event,))
        if self.cursor is not None and self.cursor not in {r["event_id"] for r in audit.history("agent")}:
            raise ValueError("Agent delivery cursor is absent from its public history")

    def _legacy_cursor(self):
        # An effect proves its model decision passed preflight. Recover only the
        # history actually submitted for that decision, never a guessed answer.
        for row in reversed(list(self.audit.index.values())):
            if row["actor"] != "agent" or row["kind"] not in {"dialogue", "tool.call", "memory.update"}:
                continue
            if not row["causes"]:
                continue
            decision = self.audit.index[row["causes"][0]]
            if decision["kind"] != "model.decision" or not decision["causes"]:
                continue
            response = self.audit.index[decision["causes"][0]]
            if response["kind"] != "model.response" or not response["causes"]:
                continue
            request = self.audit.index[response["causes"][0]]
            history = request["data"].get("input", {}).get("history", [])
            if request["kind"] == "model.request" and history:
                return history[-1]["event_id"]
        return None

    def context(self, history, memories, now):
        start = 0
        if self.cursor is not None:
            start = next(i + 1 for i, row in enumerate(history) if row["event_id"] == self.cursor)
        fresh = history[start:]
        users = [r["event_id"] for r in fresh if r["kind"] == "dialogue" and r["actor"] == "user"
                 and r['event_id'] not in self.control_receipts]
        observations = [r["event_id"] for r in fresh if r["kind"] == "tool.result" and not (
            r["data"].get("tool") == "System.wait_for_notification"
            and r["data"].get("status") == "ok" and r["data"].get("result") is None)]
        feedback = [r["event_id"] for r in fresh if r["kind"] in {
            "decision.rejected", "memory.rejected", "tool.rejected_before_execution", "permission.rejected"}]
        due = [key for key, row in memories.rows.items() if row["status"] == "active"
               and row["review_at"] is not None and row["review_at"] <= now and not memories.blocked(key)]
        reasons = []
        for active, reason in ((self.activation, "activation"), (users, "new_user_message"),
                               (observations, "tool_result"), (due, "scheduled_review"), (feedback, "runtime_feedback")):
            if active:
                reasons.append(reason)
        return {"wake_reasons": reasons or ["periodic_check"], "new_user_message_ids": users,
                "new_observation_ids": observations, "feedback_event_ids": feedback,
                "due_memory_keys": due, "last_observed_event_id": self.cursor}

    def commit(self, payload, decision, output=None):
        previous = self.cursor
        history = payload["history"]
        # Task provenance can be selectively added to a v5 request. It is not
        # part of the ordinary public dialogue stream used by the durable cursor.
        ordinary = {r["event_id"] for r in self.audit.history("agent")}
        delivered = [r for r in history if r["event_id"] in ordinary]
        self.cursor = delivered[-1]["event_id"] if delivered else self.cursor
        self.activation, self.rejections = False, 0
        turn = payload["turn"]
        if 'pending_input_ids' in turn:
            handled = set(output['handled_input_ids'])
            if not handled <= set(turn['pending_input_ids']):
                raise ValueError('Handled input IDs must be actually delivered pending inputs')
            self.pending = [ref for ref in turn['pending_input_ids'] if ref not in handled]
        self.event = self.audit.append("agent", "agent.turn_committed", {
            "previous_cursor": previous, "cursor": self.cursor, **turn,
            "meaning": "input delivered and decision applied; not proof of task completion"},
            (decision, *turn["new_user_message_ids"], *turn["new_observation_ids"], *turn["feedback_event_ids"]))

    def snapshot(self):
        return {"cursor": self.cursor, "rejections": self.rejections, 'pending_input_ids': self.pending,
                'control_receipts': self.control_receipts}
