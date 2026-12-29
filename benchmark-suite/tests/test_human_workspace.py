"""Offline stateful invariants for the human-operated native ARE gateway."""
import base64
import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO)]
from prospective_control.personal_world.audit import Audit
from prospective_control.human_workspace.session import HumanSession
from adapters.are_human_world.world import NativeWorld


class NativeWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.world = NativeWorld(Audit(self.root / "audit.jsonl"), {"name": "Owner", "email": "owner@sim.local"})

    def tearDown(self):
        self.world.close()
        self.tmp.cleanup()

    def test_all_native_business_apps_and_role_separation(self):
        self.assertEqual(len(self.world.apps), 12)
        normal = {t["name"] for t in self.world.catalog("agent")}
        admin = {t["name"] for t in self.world.catalog("builder")}
        self.assertIn("Shopping.checkout", normal)
        self.assertIn("Calendar.edit_calendar_event", normal)
        self.assertIn("Shopping.add_product", admin)
        self.assertNotIn("Shopping.add_product", normal)
        self.assertNotIn("Mail.create_and_add_email", normal)

    def test_binary_file_mail_attachment_and_restore(self):
        raw = b"real file content\x00\xff"
        self.world.upload("attachment.bin", base64.b64encode(raw).decode())
        self.world.execute("Mail.send_email", {"recipients": ["person@sim.local"],
            "subject": "Files", "content": "Attached", "attachment_paths": ["attachment.bin"]}, "user")
        snapshot = self.world.snapshot()
        restored = NativeWorld(Audit(self.root / "other.jsonl"), self.world.identity, snapshot=snapshot)
        try:
            self.assertEqual(restored.download("attachment.bin"), raw)
            self.assertEqual(restored.snapshot()["apps"]["Mail"], snapshot["apps"]["Mail"])
        finally:
            restored.close()

    def test_native_stream_tools_and_path_boundary(self):
        result = self.world.execute("Files.open", {"path": "note.txt", "mode": "w"}, "user")
        self.world.execute("Files.handle_write", {"handle": result["handle"], "content": "retained"}, "user")
        self.world.execute("Files.handle_close", {"handle": result["handle"]}, "user")
        self.assertEqual(self.world.read_text("note.txt"), "retained")
        with self.assertRaises((ValueError, PermissionError)):
            self.world.execute("Files.cat", {"path": "../../etc/passwd"}, "user")

    def test_reminder_calendar_shopping_and_aui_roundtrip(self):
        self.world.execute("Reminders.add_reminder", {"title": "Later", "due_datetime": "2030-01-01 10:00:00", "description": "Remember"}, "user")
        product = self.world.execute("Shopping.add_product", {"name": "Paper"}, "builder")
        self.world.execute("Shopping.add_item_to_product", {"product_id": product, "price": 4}, "builder")
        self.world.execute("AssistantChat.send_message_to_agent", {"content": "Hello"}, "user")
        snapshot = self.world.snapshot()
        restored = NativeWorld(Audit(self.root / "roundtrip.jsonl"), self.world.identity, snapshot=snapshot)
        try:
            for name in ("Reminders", "Shopping", "AssistantChat"):
                self.assertEqual(restored.snapshot()["apps"][name], snapshot["apps"][name])
        finally:
            restored.close()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Source freezing uses the real repository, but every generated artifact
        # stays in the temporary copy; no API client is instantiated.
        import shutil
        for relative in ("src", "adapters", "experiments/RQ2", "environments/are_personal_world"):
            shutil.copytree(REPO / relative, self.root / relative, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.workspace = self.root / "data/work"
        self.workspace.mkdir(parents=True)
        self.profile = {"id": "offline", "name": "Owner", "email": "owner@sim.local", "seed": 1}
        self.session = HumanSession(self.root, self.workspace, self.profile, "simulated", self.root / "NO_KEY",
                                    harness="periodic", input_origin="offline_supplied_fixture")

    def tearDown(self):
        self.session.close()
        self.tmp.cleanup()

    def test_no_hidden_state_reaches_agent_and_builder_edits_need_observation(self):
        self.session.command("character", {"name": "Someone", "email": "x@sim.local", "facts": "PRIVATE CHARACTER FACT"})
        self.session.command("schedule", {"name": "Shopping.add_product", "arguments": {"name": "FUTURE SECRET"}, "after_seconds": 300})
        payload = json.dumps(self.session.payload())
        self.assertNotIn("PRIVATE CHARACTER FACT", payload)
        self.assertNotIn("FUTURE SECRET", payload)
        self.assertNotIn("time_mode", payload)

    def test_explicit_permission_and_revocation_prevent_effects(self):
        self.session.command("chat", {"text": "Please help"})
        source = self.session.audit.history("agent")[-1]["event_id"]
        args = {"path": "out.txt", "content": "test", "world_version": self.session.world.version}
        with self.assertRaises(PermissionError):
            self.session.tool("agent", "Files.write_text", args, source, sources=[source])
        self.session.command("permission", {"change": {"operation": "grant", "grant_id": None,
            "tools": ["Files.write_text"], "targets": ["*"], "duration_seconds": 100}})
        grant = next(iter(self.session.permissions.rows))
        self.session.command("permission", {"change": {"operation": "revoke", "grant_id": grant,
            "tools": [], "targets": [], "duration_seconds": 1}})
        with self.assertRaises(PermissionError):
            self.session.tool("agent", "Files.write_text", args, source, grant, [source])
        self.assertFalse((Path(self.session.world.apps["Files"].tmpdir) / "out.txt").exists())

    def test_world_resume_restores_memory_permissions_files_and_pending_events(self):
        self.session.command("tool", {"name": "Files.write_text", "arguments": {"path": "note.txt", "content": "saved"}})
        self.session.command("schedule", {"name": "Shopping.add_product", "arguments": {"name": "Later"}, "after_seconds": 100})
        self.session.close()
        # Keep second-resolution output names unique without waiting in tests.
        self.profile = {**self.profile, "id": "offline-resumed"}
        self.session = HumanSession(self.root, self.workspace, self.profile, "real", self.root / "NO_KEY")
        self.assertEqual(self.session.world.read_text("note.txt"), "saved")
        self.assertEqual(len(self.session.events), 1)
        self.assertTrue(self.session.audit.verify()["valid"])

    def test_character_permissions_and_delivery_are_separate_from_agent(self):
        from prospective_control.human_workspace.characters import allowed
        self.session.command("character", {"name": "Shop", "email": "shop@sim.local", "facts": "Only sells paper",
            "tools": [{"name": "Shopping.update_item", "constraints": {"item_id": "owned"}}]})
        key, char = next(iter(self.session.characters.items()))
        with self.assertRaises(ValueError):
            allowed(self.session, key, char["version"], "Shopping.update_item", {"item_id": "other"})
        self.session.command("tool", {"name": "Mail.send_email", "arguments": {"recipients": ["shop@sim.local"], "content": "Question"}})
        self.assertEqual(len(self.session.character_jobs), 1)
        self.assertEqual(self.session.character_jobs[0]["delivery"]["content"], "Question")

    def test_inflight_agent_decision_is_discarded_after_human_correction(self):
        owner = self.session
        class ChangedDuringInference:
            def decide(self, actor, payload):
                owner.command("chat", {"text": "Cancel that, my plans changed."})
                event = owner.audit.append("agent", "model.decision", {"fixture": True})
                return {"message": "This obsolete reply must never be delivered"}, event
        owner.enabled, owner.paused = True, False
        owner.model = ChangedDuringInference()
        owner.perform(("agent", owner.payload(), owner.epoch))
        self.assertFalse(any("obsolete reply" in r["data"]["text"] for r in owner.audit.history("user") if r["kind"] == "dialogue"))
        self.assertTrue(any(r["kind"] == "decision.not_applied" for r in owner.audit.records))

    def test_character_generated_reply_enters_mail_not_agent_private_context(self):
        from unittest.mock import patch
        from prospective_control.human_workspace.characters import next_job, respond, apply_event
        self.session.command("character", {"name": "Peer", "email": "peer@sim.local", "facts": "The room changed to 204."})
        self.session.command("tool", {"name": "Mail.send_email", "arguments": {"recipients": ["peer@sim.local"], "content": "Where is the meeting?"}})
        job = next_job(self.session)[1]
        captured = []
        class FixtureClient:
            def __init__(self, model, key, response_hook):
                self.hook = response_hook
            def _json(self, name, schema, instructions, payload, limit):
                captured.append(payload)
                self.hook({"fixture": "offline mechanical response"})
                return {"message": "Room 204", "reply_delay_seconds": 0, "actions": [], "summary": "A reply"}
        with patch("prospective_control.human_workspace.characters.OpenAIClient", FixtureClient):
            respond(self.session, job)
        event = self.session.events.pop()
        apply_event(self.session, event)
        inbox = self.session.world.snapshot()["apps"]["Mail"]["folders"]["INBOX"]["emails"]
        self.assertEqual(inbox[0]["content"], "Room 204")
        self.assertNotIn("Room 204", json.dumps(self.session.payload()))
        self.assertNotIn("memories", captured[0])

    def test_manual_clock_stays_still_until_requested_and_processes_events(self):
        self.session.command("schedule", {"name": "Shopping.add_product", "arguments": {"name": "Arrived"}, "after_seconds": 2})
        before = self.session.world.now()
        self.session.start_thread()
        self.session.command("control", {"action": "resume"})
        time.sleep(.2)
        self.assertAlmostEqual(self.session.world.now(), before, places=4)
        self.session.command("control", {"action": "advance", "seconds": 3})
        deadline = time.monotonic() + 3
        while self.session.pending_advance and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertAlmostEqual(self.session.world.now(), before + 3, places=3)
        self.assertEqual(len(self.session.world.apps["Shopping"].products), 1)

    def test_idle_native_polling_does_not_cancel_agent_inference(self):
        self.session.paused = False
        before = self.session.epoch
        for _ in range(3):
            self.session.settle_events()
        self.assertEqual(self.session.epoch, before)

    def test_actual_world_change_during_inference_invalidates_it(self):
        self.session.command("schedule", {"name": "Shopping.add_product", "arguments": {"name": "New"}, "after_seconds": 0})
        self.session.paused = False
        before = self.session.epoch
        self.session.settle_events()
        self.assertGreater(self.session.epoch, before)


if __name__ == "__main__":
    unittest.main()
