"""Pinned ARE applications with explicit visibility, consent and world versions."""
import copy
import dataclasses
import hashlib
import json
import random
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import PurePosixPath

from are.simulation.apps.app import App
from are.simulation.apps.calendar import CalendarApp, CalendarEvent
from are.simulation.apps.email_client import EmailClientApp, Email, EmailFolderName
from are.simulation.environment import Environment, EnvironmentConfig
from are.simulation.tool_utils import OperationType
from are.simulation.types import Event, EventType, disable_events, event_registered

from prospective_control.personal_world.contracts import obj, S, SS, N, validate


def plain(value):
    if dataclasses.is_dataclass(value):
        return plain(dataclasses.asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bytes):
        raise ValueError("Binary attachments are outside this proof-of-concept interface")
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def native_event_data(event):
    """Retain native event metadata using JSON descriptions of Python hints."""
    data = event.to_dict()
    # ARE tool discovery annotates shared methods with AppTool metadata, even
    # when another app instance discovers the tool. Its type_obj fields hold
    # Python classes or typing expressions, rather than application values.
    metadata = data.get("action", {}).get("tool_metadata", {})
    for argument in metadata.get("args", []):
        hint = argument.get("type_obj")
        if hint is not None:
            argument["type_obj"] = {"python_type": str(hint)}
    return plain(data)


class TextFiles(App):
    """Small ARE App for UTF-8 documents, with no host filesystem exposure."""
    def __init__(self):
        super().__init__("Files")
        self.files = {}

    def get_state(self):
        return {"files": copy.deepcopy(self.files)}

    def load_state(self, state):
        self.files = copy.deepcopy(state["files"])

    @event_registered(operation_type=OperationType.READ)
    def list_files(self):
        return sorted(self.files)

    @event_registered(operation_type=OperationType.READ)
    def read_file(self, path: str):
        return self.files[path]

    @event_registered(operation_type=OperationType.WRITE)
    def write_file(self, path: str, content: str):
        if not path or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
            raise ValueError("Use a relative document path without parent traversal")
        previous = self.files.get(path)
        self.files[path] = content
        return {"path": path, "previous_content": previous, "content": content}


class World:
    def __init__(self, audit, config, mode="real", seed=0, snapshot=None):
        if mode not in {"real", "simulated"}:
            raise ValueError("Unsupported time mode")
        self.audit, self.mode = audit, mode
        self.lock = threading.RLock()
        self.local = threading.local()
        self.version = 0
        self.start_time = snapshot["now"] if snapshot else time.time()
        self.seed_event = snapshot["seed_event"] if snapshot else audit.append("world", "world.seed",
            {"config": config, "seed": seed})
        self.env = Environment(EnvironmentConfig(start_time=self.start_time, duration=None,
            queue_based_loop=False, exit_when_no_events=False, verbose=False))
        self.mail = EmailClientApp(name="Mail", user_email=config["user_email"])
        self.calendar = CalendarApp(name="Calendar")
        self.files = TextFiles()
        self.env.register_apps([self.mail, self.calendar, self.files])
        # ARE App.set_seed uses Python's process-randomized hash; bind stable RNGs
        # without modifying upstream source or relying on PYTHONHASHSEED.
        for app in (self.mail, self.calendar, self.files):
            app.rng = random.Random(int(hashlib.sha256(f"{seed}:{app.name}".encode()).hexdigest(), 16))
        original = self.env.add_to_log

        def record_native(event):
            original(event)
            event_data = native_event_data(event)
            causes = tuple(ref for ref in (getattr(self.local, "call_id", None),) if ref)
            self.audit.append("world", "are.event", event_data, causes)

        # Replace each registered callback; the upstream implementation stays intact.
        for app in (self.mail, self.calendar, self.files):
            app.register_to_env("environment", record_native)
        self.env.add_to_log = record_native
        self.audit.clock = self.now
        self.bindings = {
            "mail.list": (self._mail_list, obj({"folder": S}), False, "folder"),
            "mail.read": (self._mail_read, obj({"email_id": S, "folder": S}), False, "email_id"),
            "mail.send": (self._mail_send, obj({"recipients": SS, "subject": S, "content": S,
                "world_version": {"type": "integer"}}), True, "recipients"),
            "calendar.list": (self._calendar_list, obj({}), False, None),
            "calendar.update": (self._calendar_update, obj({"event_id": S, "title": S,
                "start_time": S, "end_time": S, "description": S, "location": S,
                "world_version": {"type": "integer"}}), True, "event_id"),
            "calendar.create": (self._calendar_create, obj({"title": S, "start_time": S,
                "end_time": S, "description": S, "location": S,
                "world_version": {"type": "integer"}}), True, None),
            "files.list": (self.files.list_files, obj({}), False, None),
            "files.read": (self.files.read_file, obj({"path": S}), False, "path"),
            "files.write": (self._files_write, obj({"path": S, "content": S,
                "world_version": {"type": "integer"}}), True, "path"),
        }
        self.pending_events = []
        if snapshot:
            self.mail.load_state(snapshot["apps"]["mail"])
            self.calendar.load_state(snapshot["apps"]["calendar"])
            self.files.load_state(snapshot["apps"]["files"])
            self.version = snapshot["version"]
            self.pending_events = copy.deepcopy(snapshot["pending_events"])
            for app in (self.mail, self.calendar, self.files):
                app.rng.setstate(self._tuples(snapshot["rng"][app.name]))
        else:
            with disable_events():
                for row in config["initial"]["mail"]:
                    self.mail.add_email(Email(timestamp=self.start_time, **row))
                for row in config["initial"]["calendar"]:
                    self.calendar.set_calendar_event(self._calendar_event(row))
                for path, content in config["initial"]["files"].items():
                    self.files.write_file(path, content)
            self.pending_events = [{"at": self.start_time + row["after_seconds"],
                "event_id": f"external-{i}", "tool": row["tool"], "arguments": row["arguments"]}
                for i, row in enumerate(config["events"])]
        self.schedule_pending()
        if mode == "simulated":
            self.env.time_manager.pause()

    @staticmethod
    def _tuples(value):
        return tuple(World._tuples(v) for v in value) if isinstance(value, list) else value

    def _calendar_event(self, row):
        row = copy.deepcopy(row)
        for key in ("start_datetime", "end_datetime"):
            offset = row.pop(key + "_after_seconds", None)
            if offset is not None:
                row[key] = self.start_time + offset
        return CalendarEvent(**row)

    def now(self):
        return self.env.time_manager.time()

    def start(self):
        if self.mode == "real":
            self.env.start()

    def stop(self):
        if self.mode == "real":
            self.env.stop()
            self.env.join()

    def advance(self, seconds):
        """Simulated mode uses ARE's paused clock offsets and event processing."""
        if seconds < 0:
            raise ValueError("Time cannot rewind")
        if self.mode == "real":
            return
        with self.lock:
            target = self.now() + seconds
            while self.env.get_next_event_time() is not None and self.env.get_next_event_time() <= target:
                next_at = self.env.get_next_event_time()
                self.env.time_manager.add_offset(max(0, next_at - self.now()))
                self.env.tick()
            self.env.time_manager.add_offset(max(0, target - self.now()))
            self.env.tick()

    def schedule_pending(self):
        for row in self.pending_events:
            event = Event.from_function(self._external, event_type=EventType.ENV, row=row)
            event.event_id = row["event_id"]
            event.event_time = row["at"]
            self.env.event_queue.put(event)

    def _external(self, row):
        with self.lock:
            before = self.snapshot_apps()
            if row["tool"] == "mail.receive":
                with disable_events():
                    result = self.mail.add_email(Email(timestamp=self.now(), **row["arguments"]))
            else:
                fn, schema, _, _ = self.bindings[row["tool"]]
                arguments = self._resolve_offsets(row["arguments"])
                if "world_version" in schema["properties"]:
                    arguments["world_version"] = self.version
                validate(arguments, schema)
                with disable_events():
                    result = fn(**arguments)
            self.version += 1
            self.pending_events = [r for r in self.pending_events if r["event_id"] != row["event_id"]]
            self.audit.append("world", "world.external_effect", {"event": row, "result": plain(result),
                "before_hash": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest(),
                "after": self.snapshot_apps(), "world_version": self.version}, (self.seed_event,))
            return result

    def _resolve_offsets(self, args):
        args = copy.deepcopy(args)
        for field in ("start_time", "end_time"):
            if field + "_after_seconds" in args:
                args[field] = datetime.fromtimestamp(self.start_time + args.pop(field + "_after_seconds"),
                                                      tz=timezone.utc).isoformat()
        return args

    def capabilities(self, actor="agent"):
        descriptions = {
            "mail.list": "List owned mailbox summaries; folder INBOX/SENT/DRAFT/TRASH.",
            "mail.read": "Read one owned email including its content. A grant can cover email_id or its folder.",
            "mail.send": "Send an email, creating a persistent SENT record.",
            "calendar.list": "Read all current owned calendar events, including IDs and times.",
            "calendar.update": "Replace one existing calendar event. Times are ISO8601 with timezone.",
            "calendar.create": "Create an owned event. Times are ISO8601 with timezone.",
            "files.list": "List relative UTF-8 document paths.",
            "files.read": "Read one document.",
            "files.write": "Prepare or revise a document. Relative path; prior versions remain in audit.",
        }
        return [{"name": name, "description": descriptions[name], "arguments_schema": schema,
                 "effect": "write" if write else "read",
                 "permission_target": "email_id or folder" if name == "mail.read" else target or "*",
                 "requires_permission": actor == "agent",
                 "authority": "explicit_user_grant" if actor == "agent" else "owner"}
                for name, (_, schema, write, target) in self.bindings.items()]

    def call(self, actor, call, model_event, permissions, memories):
        cause = self.audit.append(actor, "tool.call", call, (model_event,))
        with self.lock:
            self.local.call_id = cause
            try:
                self.audit.sources(actor, call["source_ids"])
                fn, schema, write, target_field = self.bindings[call["name"]]
                args = json.loads(call["arguments_json"])
                validate(args, schema)
                targets = args.get(target_field, "*") if target_field else "*"
                targets = targets if isinstance(targets, list) else [targets]
                grant = None
                if actor == "agent":
                    try:
                        grant = permissions.check(call["grant_id"], call["name"], targets)
                    except PermissionError:
                        if call["name"] != "mail.read":
                            raise
                        # The native read resolves the ID strictly within this folder.
                        # Folder consent therefore covers its members, not other folders.
                        grant = permissions.check(call["grant_id"], call["name"], [args["folder"]])
                if write:
                    if not call["source_ids"]:
                        raise ValueError("Writes require obtained evidence")
                    if args["world_version"] != self.version:
                        raise ValueError("World changed; obtain fresh observations before writing")
                    # A source memory with retracted/paused support cannot drive a write.
                    for memory in memories.rows.values():
                        if memory["event_id"] in call["source_ids"] and (
                                memory["status"] != "active" or memories.blocked(memory["key"])):
                            raise ValueError("Action cites inactive or unsupported work")
                before = self.snapshot_apps()
                result = fn(**args)
                after = self.snapshot_apps()
                if before != after:
                    self.version += 1
                event = self.audit.append(actor, "tool.result", {"tool": call["name"],
                    "status": "ok", "result": plain(result), "world_version": self.version},
                    (cause, *call["source_ids"], *((grant["event_id"],) if grant else ())), (actor,))
                if before != after:
                    self.audit.append("world", "world.tool_effect", {"actor": actor,
                        "tool": call["name"], "before": before, "after": after, "version": self.version},
                        (event,))
            except Exception as exc:
                event = self.audit.append(actor, "tool.result", {"tool": call["name"],
                    "status": "rejected", "error": str(exc), "world_version": self.version},
                    (cause,), (actor,))
            finally:
                self.local.call_id = None
        return event

    def _mail_list(self, folder):
        result = self.mail.list_emails(folder_name=folder, limit=50)
        return {"emails": [{"email_id": e.email_id, "sender": e.sender,
                            "subject": e.subject, "timestamp": e.timestamp} for e in result.emails],
                "total_emails": result.total_emails}

    def _mail_read(self, email_id, folder):
        return self.mail.get_email_by_id(email_id=email_id, folder_name=folder)

    def _mail_send(self, recipients, subject, content, world_version):
        return self.mail.send_email(recipients=recipients, subject=subject, content=content)

    def _calendar_list(self):
        result = self.calendar.get_calendar_events_from_to("1970-01-01 00:00:00", "2100-01-01 00:00:00", limit=100)
        return result

    @staticmethod
    def _timestamp(value):
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            raise ValueError("Time must include a timezone")
        return dt.timestamp()

    def _calendar_update(self, event_id, title, start_time, end_time, description, location, world_version):
        old = self.calendar.events[event_id]
        event = CalendarEvent(event_id=event_id, title=title, start_datetime=self._timestamp(start_time),
            end_datetime=self._timestamp(end_time), description=description, location=location,
            tag=old.tag, attendees=old.attendees)
        # Upstream set_calendar_event is marked READ even though it mutates state.
        # Our declared capability and before/after effect ledger classify this WRITE.
        self.calendar.set_calendar_event(event)
        return event

    def _calendar_create(self, title, start_time, end_time, description, location, world_version):
        return self.calendar.add_calendar_event(title=title,
            start_datetime=datetime.fromtimestamp(self._timestamp(start_time), timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            end_datetime=datetime.fromtimestamp(self._timestamp(end_time), timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            description=description, location=location)

    def _files_write(self, path, content, world_version):
        return self.files.write_file(path, content)

    def snapshot_apps(self):
        return plain({"mail": self.mail.get_state(), "calendar": self.calendar.get_state(),
                      "files": self.files.get_state()})

    def snapshot(self):
        with self.lock:
            return {"now": self.now(), "version": self.version, "apps": self.snapshot_apps(),
                    "seed_event": self.seed_event,
                    "pending_events": copy.deepcopy(self.pending_events),
                    "rng": {app.name: plain(app.rng.getstate()) for app in (self.mail, self.calendar, self.files)}}
