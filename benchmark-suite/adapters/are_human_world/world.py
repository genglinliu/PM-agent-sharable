"""Pinned native apps, complete tool discovery, JSON transport and snapshots.

Upstream code is unmodified. Files, reminders, AUI timestamps and ongoing rides
need explicit persistence adapters beyond the upstream get_state contracts.
"""
import base64
import copy
import dataclasses
import glob
import hashlib
import inspect
import io
import json
import random
import tempfile
import time
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from pydantic import BaseModel, TypeAdapter

from are.simulation.environment import Environment, EnvironmentConfig
from are.simulation.apps.contacts import ContactsApp
from are.simulation.apps.email_client import EmailClientV2
from are.simulation.apps.messaging_v2 import MessagingAppV2
from are.simulation.apps.calendar_v2 import CalendarV2
from are.simulation.apps.reminder import ReminderApp, Reminder
from are.simulation.apps.shopping import ShoppingApp
from are.simulation.apps.cab import CabApp
from are.simulation.apps.city import CityApp
from are.simulation.apps.apartment_listing import ApartmentListingApp
from are.simulation.apps.sandbox_file_system import SandboxLocalFileSystem
from are.simulation.apps.agent_user_interface import AgentUserInterface, AUIMessage, Sender
from are.simulation.apps.system import SystemApp
from are.simulation.types import disable_events
from are.simulation.agents.multimodal import Attachment
from are.simulation.notification_system import Message, MessageType, MessageQueue

from prospective_control.personal_world.audit import digest
from .clock import WallClockTimeManager


def plain(value):
    if isinstance(value, BaseModel):
        return plain(value.model_dump(mode="python"))
    if dataclasses.is_dataclass(value):
        return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return {"$datetime": value.isoformat()}
    if isinstance(value, bytes):
        return {"$bytes": base64.b64encode(value).decode(), "sha256": hashlib.sha256(value).hexdigest()}
    if isinstance(value, dict):
        result = {str(plain(k)): plain(v) for k, v in value.items()}
        if set(result) in ({"$bytes", "sha256"}, {"$datetime"}, {"$dict"}):
            return {"$dict": result}
        return result
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unsupported native result: {type(value).__name__}")


def unplain(value):
    if isinstance(value, dict):
        if set(value) == {"$dict"}:
            return {k: unplain(v) for k, v in value["$dict"].items()}
        if set(value) == {"$bytes", "sha256"}:
            data = base64.b64decode(value["$bytes"], validate=True)
            if hashlib.sha256(data).hexdigest() != value["sha256"]:
                raise ValueError("Corrupt binary content")
            return data
        if set(value) == {"$datetime"}:
            return datetime.fromisoformat(value["$datetime"])
        return {k: unplain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unplain(v) for v in value]
    return value


def native_event(value):
    """Native event metadata includes Python types and live stream objects.

    Preserve their descriptions explicitly, rather than pretending they are JSON
    application values. Actual file bytes live in tool effects and checkpoints.
    """
    if isinstance(value, dict):
        return {str(k): native_event(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [native_event(v) for v in value]
    try:
        return plain(value)
    except TypeError:
        if hasattr(value, "read") and hasattr(value, "close"):
            return {"native_stream": type(value).__name__, "mode": getattr(value, "mode", None)}
        return {"python_metadata_type": type(value).__name__, "representation": str(value)}


class NativeWorld:
    def __init__(self, audit, identity, seed=0, snapshot=None, time_mode="simulated", finance_config=None, repo=None):
        if time_mode not in {"real", "simulated"}:
            raise ValueError("Invalid time mode")
        self.audit, self.identity, self.seed = audit, identity, seed
        self.time_mode = time_mode
        self.handles, self.registry = {}, {}
        self.restoration_adjustments = []
        self.native_revision = 0
        self.version = snapshot["version"] if snapshot else 0
        initial_time = snapshot["now"] if snapshot and time_mode == "simulated" else time.time()
        self.env = Environment(EnvironmentConfig(start_time=initial_time,
            duration=None, queue_based_loop=False, exit_when_no_events=False, verbose=False))
        if time_mode == "real":
            self.env.time_manager = WallClockTimeManager()
            self.env.start_time = self.env.time_manager.start_time
            self.env.current_time = self.now()
            self.env.notification_system.initialize(self.env.time_manager)
        self.scratch = tempfile.TemporaryDirectory(prefix="personal-world-")
        fs = SandboxLocalFileSystem(name="Files", sandbox_dir=self.scratch.name)
        # macOS temporary directories may begin with /var -> /private/var.
        # Use one canonical root for checks and native relative-path results.
        fs.tmpdir = str(Path(fs.tmpdir).resolve())
        fs.local_fs.base_root = fs.tmpdir
        self._native_validate_path = fs._validate_path
        # Apply the boundary to internal app operations too: attachment names
        # are joined by native Mail/Messaging after the public arguments check.
        fs._validate_path = lambda path: str(self._path(path))
        aui = AgentUserInterface()
        aui.name = "AssistantChat"
        aui.set_cli(False)
        aui.set_wait_for_user_response(False)
        self.apps = {
            "Contacts": ContactsApp(name="Contacts"),
            "Mail": EmailClientV2(name="Mail", user_email=identity["email"]),
            "Messaging": MessagingAppV2(name="Messaging", current_user_name=identity["name"],
                current_user_id=hashlib.sha256(f"{seed}:Messaging:{identity['email']}".encode()).hexdigest()[:32]),
            "Calendar": CalendarV2(name="Calendar"), "Reminders": ReminderApp(name="Reminders"),
            "Files": fs, "Shopping": ShoppingApp(name="Shopping"), "Cab": CabApp(name="Cab"),
            "Apartments": ApartmentListingApp(name="Apartments"), "City": CityApp(name="City"),
            "AssistantChat": aui, "System": SystemApp(name="System")}
        self.finance = None
        if finance_config is not None:
            from adapters.are_finance.apps import FinanceEnvironment
            if time_mode == 'simulated' and finance_config.get('mode', 'live') == 'live':
                raise ValueError('Live financial data requires real time; choose the replay configuration for manual time')
            if snapshot is None and time_mode == 'simulated' and finance_config.get('replay_start_at'):
                desired = datetime.fromisoformat(finance_config['replay_start_at']).timestamp()
                self.env.time_manager.add_offset(desired - self.now())
            self.finance = FinanceEnvironment(finance_config, repo or Path(__file__).resolve().parents[2],
                self.now, snapshot.get('finance_feed') if snapshot else None)
            self.apps.update({app.name: app for app in self.finance.apps})
        self.env.register_apps(list(self.apps.values()))
        # Do not use native System.wait_for_notification's queue-draining loop:
        # human input and manual time must stay under our event controller.
        self.apps["System"].wait_for_next_notification = lambda: None
        if time_mode == "simulated":
            self.env.time_manager.pause()
        if snapshot and time_mode == "simulated":
            # App construction must not advance a manually controlled world.
            self.env.time_manager.add_offset(snapshot["now"] - self.now())
        self.audit.clock = self.now
        self.cause = None
        original = self.env.add_to_log
        def record(event):
            original(event)
            self.native_revision += 1
            self.audit.append("world", "are.event", native_event(event.to_dict()),
                              (self.cause,) if self.cause else ((self.initial_event,) if hasattr(self, "initial_event") else ()))
        self.env.add_to_log = record
        for name, app in self.apps.items():
            app.register_to_env("environment", record)
            app.rng = random.Random(int(hashlib.sha256(f"{seed}:{name}".encode()).hexdigest(), 16))
            groups = {"app": app.get_tools(), "user": app.get_user_tools(),
                      "environment": app.get_env_tools(), "data": app.get_data_tools()}
            for role, tools in groups.items():
                for tool in tools:
                    key = name + "." + tool.func_name
                    if key not in self.registry:
                        properties, required = {}, []
                        parameters = inspect.signature(tool.function).parameters
                        for arg in tool.args:
                            try:
                                spec = TypeAdapter(arg.type_obj).json_schema()
                            except Exception:
                                spec = {}
                            spec["description"] = arg.description or ""
                            if parameters[arg.name].kind == inspect.Parameter.VAR_KEYWORD:
                                spec["default"] = {}
                            elif arg.has_default:
                                spec["default"] = plain(arg.default)
                            else:
                                required.append(arg.name)
                            properties[arg.name] = spec
                        self.registry[key] = {"call": tool, "app": name, "roles": [],
                            "arguments": {"type": "object", "properties": properties, "required": required},
                            "description": tool.function_description or "",
                            "write": tool.write_operation is not False}
                    self.registry[key]["roles"].append(role)
        # ARE 1.2.0 omits the write annotation on this editing operation.
        self.registry["Calendar.edit_calendar_event"]["write"] = True
        self._file_helpers()
        self.registry["Files.cat"]["call"] = self.cat
        if snapshot:
            try:
                self.restore(snapshot)
            except Exception:
                self.close()
                raise
        # Native reminders are checked on ticks. Their native max date used a
        # constructor clock; bind it to this world's timeline.
        if not snapshot:
            from datetime import timedelta
            self.apps["Reminders"].max_future_datetime = datetime.fromtimestamp(self.now(), timezone.utc) + timedelta(weeks=12)
        self.initial_event = self.audit.append("world", "world.initialized", {"seed": seed,
            "identity": identity, "restored": snapshot is not None,
            "clock_policy": "wall_clock" if time_mode == "real" else "manual_simulated",
            "snapshot_hash": digest(snapshot) if snapshot else None,
            "restoration_adjustments": self.restoration_adjustments,
            "state_hash": digest(self.snapshot()), "upstream": "ARE 1.2.0; unmodified"})

    def now(self):
        return self.env.time_manager.time()

    def ensure_messaging_identity(self, name):
        """Register a public messaging participant; the caller audits effects."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Messaging participant name cannot be empty")
        app = self.apps["Messaging"]
        app.add_users([name])
        return app.get_user_id(name)

    def _file_helpers(self):
        def add(name, fields, required, fn, write):
            self.registry["Files." + name] = {"call": fn, "app": "Files", "roles": ["app"],
                "description": "JSON transport helper around native sandbox file operations: " + name,
                "arguments": {"type": "object", "properties": fields, "required": required}, "write": write}
        string = {"type": "string"}
        add("read_text", {"path": string}, ["path"], self.read_text, False)
        add("write_text", {"path": string, "content": string}, ["path", "content"], self.write_text, True)
        add("upload", {"path": string, "base64": string}, ["path", "base64"], self.upload, True)
        add("download", {"path": string}, ["path"], self.download, False)
        add("handle_read", {"handle": string, "size": {"type": "integer"}}, ["handle"],
            lambda handle, size=-1: self.handles[handle].read(size), False)
        add("handle_write", {"handle": string, "content": string, "binary": {"type": "boolean"}},
            ["handle", "content"], self.handle_write, True)
        add("handle_seek", {"handle": string, "offset": {"type": "integer"}, "whence": {"type": "integer"}},
            ["handle", "offset"], lambda handle, offset, whence=0: self.handles[handle].seek(offset, whence), False)
        add("handle_close", {"handle": string}, ["handle"], self.handle_close, True)

    def _path(self, path):
        fs = self.apps["Files"]
        base = Path(fs.tmpdir).resolve()
        native_path = Path(self._native_validate_path(path))
        try:
            candidate = base / native_path.relative_to(Path(fs.tmpdir))
        except ValueError:
            raise ValueError("Path escapes workspace files") from None
        if not candidate.resolve().is_relative_to(base):
            raise ValueError("Path escapes workspace files")
        for part in (candidate, *candidate.parents):
            if part == base:
                break
            if part.is_symlink():
                raise ValueError("Symlinks are outside the workspace file contract")
        return candidate

    def read_text(self, path):
        self._path(path)
        with self.apps["Files"].open(path, "r") as stream:
            return stream.read()

    def cat(self, path, recursive=False, on_error="raise", **kwargs):
        """Retain native file reads while supporting its advertised multi-read.

        ARE's fallback filesystem rejects dictionary results, and pinned fsspec
        includes directories in recursive expansion. Read each expanded file
        with the native logged scalar operation instead.
        """
        fs = self.apps["Files"]
        candidate = self._path(path)
        if not glob.has_magic(path) and not (recursive and candidate.is_dir()):
            return fs.cat(path, on_error=on_error, **kwargs)
        if on_error not in {"raise", "omit", "return"}:
            raise ValueError("Invalid file read error policy")
        result = {}
        for expanded in fs.local_fs.fs.expand_path(str(candidate), recursive=recursive):
            if Path(expanded).is_dir():
                continue
            virtual = fs._get_relative_path(expanded)
            self._path(virtual)
            try:
                result[virtual] = fs.cat(virtual, **kwargs)
            except Exception as exc:
                if on_error == "raise":
                    raise
                if on_error == "return":
                    result[virtual] = {"error": type(exc).__name__, "message": str(exc)}
        return result

    def write_text(self, path, content):
        self._path(path)
        with self.apps["Files"].open(path, "w") as stream:
            count = stream.write(content)
        return {"path": path, "characters": count}

    def upload(self, path, base64):
        import base64 as codec
        self._path(path)
        content = codec.b64decode(base64, validate=True)
        with self.apps["Files"].open(path, "wb") as stream:
            stream.write(content)
        return {"path": path, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}

    def download(self, path):
        self._path(path)
        with self.apps["Files"].open(path, "rb") as stream:
            return stream.read()

    def handle_write(self, handle, content, binary=False):
        stream = self.handles[handle]
        result = stream.write(base64.b64decode(content, validate=True) if binary else content)
        stream.flush()
        return result

    def handle_close(self, handle):
        self.handles.pop(handle).close()
        return {"closed": handle}

    def catalog(self, actor):
        from .risk import confirmation_policy
        if actor not in {"agent", "user", "builder"}:
            raise ValueError("Unknown native tool actor")
        result = []
        for name, row in self.registry.items():
            roles = row["roles"]
            if actor != "builder" and not ("app" in roles or actor == "user" and "user" in roles):
                continue
            if actor == "agent" and "user" in roles and "app" not in roles:
                continue
            if actor == "builder" and row["app"] in {"AssistantChat", "System"}:
                continue
            if actor == "user" and name == "AssistantChat.send_message_to_user":
                continue
            args = copy.deepcopy(row["arguments"])
            if actor == "agent" and row["write"]:
                args.setdefault("properties", {})["world_version"] = {"type": "integer"}
                args.setdefault("required", []).append("world_version")
            result.append({"name": name, "app": row["app"], "description": row["description"],
                'confirmation_policy': confirmation_policy(row['app'], name, row['write']),
                "arguments": args, "write": row["write"], "native_roles": roles,
                "requires_permission": actor == "agent" and row["app"] not in {"System", "AssistantChat"},
                "permission_target": "*"})
        return result

    def execute(self, name, arguments, actor):
        allowed = {r["name"] for r in self.catalog(actor)}
        if name not in allowed:
            raise ValueError("Tool unavailable to this actor")
        arguments = copy.deepcopy(arguments)
        # JSON has one numeric type; native ARE's strict decorators distinguish
        # int and float. Normalize against the declared argument types first.
        call = self.registry[name]["call"]
        # Native tool discovery represents **kwargs as one required parameter.
        # The JSON transport exposes that map as optional and expands it here.
        parameters = inspect.signature(getattr(call, "function", call)).parameters
        variadic = next((p.name for p in parameters.values()
                         if p.kind == inspect.Parameter.VAR_KEYWORD), None)
        if variadic and variadic in arguments:
            extras = arguments.pop(variadic)
            if not isinstance(extras, dict) or any(k in parameters for k in extras):
                raise ValueError("Native keyword options must be an object without named argument overrides")
            arguments.update(extras)
        for arg in getattr(call, "args", []):
            if arg.name in arguments and arg.type_obj is not None:
                if isinstance(arguments[arg.name], bool) and arg.type_obj in (int, float):
                    raise ValueError("Boolean is not a numeric argument")
                arguments[arg.name] = TypeAdapter(arg.type_obj).validate_python(arguments[arg.name])
        # Check every exposed path before native APIs see it. No host-file paths
        # or symlink traversal is allowed, including mail/messaging attachments.
        for key, value in arguments.items():
            if key in {"path", "path1", "path2", "filepath", "file_path", "download_path", "path_to_save", "attachment_path"} and value:
                self._path(value)
            if key == "attachment_paths" and value:
                for path in value:
                    self._path(path)
        if self.registry[name]["app"] == "Files" and name.endswith(".open"):
            mode = arguments.get("mode", "rb")
            if any(flag not in "rwaxbt+" for flag in mode):
                raise ValueError("Invalid file mode")
        if self.registry[name]["app"] == "Files":
            # Native recursive operations can traverse descendants without
            # calling _validate_path again.
            if any(p.is_symlink() for p in Path(self.apps["Files"].tmpdir).rglob("*")):
                raise ValueError("Symlinks are outside the workspace file contract")
        result = self.registry[name]["call"](**arguments)
        if name == "Files.cat" and isinstance(result, dict):
            result = {self.apps["Files"]._get_relative_path(path): content
                      for path, content in result.items()}
        if isinstance(result, io.IOBase) or hasattr(result, "read") and hasattr(result, "close"):
            handle = uuid.uuid4().hex
            self.handles[handle] = result
            return {"handle": handle, "mode": getattr(result, "mode", None),
                    "note": "Use Files.handle_read/write/seek/close; handles do not survive restart"}
        return plain(result)

    def snapshot(self):
        states = {}
        for name, app in self.apps.items():
            if name in {"Files", "Reminders", "System"}:
                continue
            states[name] = plain(app.get_state())
        states["Reminders"] = plain(self.apps["Reminders"].reminders)
        states["Reminders_runtime"] = plain({key: getattr(self.apps["Reminders"], key)
            for key in ("max_future_datetime", "max_reminder_repetitions")})
        states["Cab_ongoing"] = plain(self.apps["Cab"].on_going_ride)
        states["System"] = plain(self.apps["System"].wait_for_notification_timeout)
        states["City_runtime"] = {k: getattr(self.apps["City"], k) for k in
                                  ("api_call_count", "rate_limit_time", "rate_limit_exceeded")}
        # Keep native source notifications separate from permission-free AUI
        # history. Sessions may show these to the human, never as agent dialogue.
        states["Notifications"] = plain(self.env.notification_system.message_queue.list_view())
        states["Files"] = {}
        base = Path(self.apps["Files"].tmpdir)
        for stream in self.handles.values():
            if not stream.closed and stream.writable():
                stream.flush()
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                raise ValueError("Symlinks are outside the workspace file contract")
            states["Files"][str(path.relative_to(base))] = {"directory": True} if path.is_dir() else plain(path.read_bytes())
        result = {"now": self.now(), "time_mode": self.time_mode, "version": self.version, "apps": states,
                  "rng": {name: plain(app.rng.getstate()) for name, app in self.apps.items()}}
        if self.finance:
            result['finance_feed'] = self.finance.feed.snapshot()
        return result

    def restore(self, snapshot):
        def tuples(value):
            return tuple(tuples(v) for v in value) if isinstance(value, list) else value
        states = unplain(copy.deepcopy(snapshot["apps"]))
        owner_id = self.apps["Messaging"].current_user_id
        with disable_events():
            for name, app in self.apps.items():
                if name in {"Files", "Reminders", "System", "AssistantChat"}:
                    continue
                if name in states:
                    app.load_state(states[name])
            messaging = self.apps["Messaging"]
            if messaging.current_user_id is None:
                name = messaging.current_user_name or self.identity["name"]
                messaging.current_user_id = messaging.name_to_id.get(name, owner_id)
                messaging.current_user_name = name
                messaging.name_to_id[name] = messaging.current_user_id
                messaging.id_to_name[messaging.current_user_id] = name
                self.restoration_adjustments.append({"app": "Messaging", "field": "current_user_id",
                    "reason": "Legacy checkpoint omitted owner messaging identity", "value": messaging.current_user_id})
            # Upstream AUI.load_state rebases timestamps; retain absolute world times.
            self.apps["AssistantChat"].messages = [AUIMessage(**{**m, "sender": Sender(m["sender"])})
                                                   for m in states["AssistantChat"]["messages"]]
            self.apps["Reminders"].reminders = {k: Reminder(**v) for k, v in states["Reminders"].items()}
            for key, value in states.get("Reminders_runtime", {}).items():
                setattr(self.apps["Reminders"], key, value)
            if "Reminders_runtime" not in states:
                from datetime import timedelta
                self.apps["Reminders"].max_future_datetime = datetime.fromtimestamp(snapshot["now"], timezone.utc) + timedelta(weeks=12)
                self.restoration_adjustments.append({"app": "Reminders", "reason": "Legacy checkpoint omitted repetition configuration",
                    "fallback": "12 weeks from checkpoint time; default repetition limit"})
            cab = self.apps["Cab"]
            # Native booking shares a Ride between quotation/history/ongoing.
            # Upstream load_state reconstructs separate objects for each list.
            rides = {ride.ride_id: ride for ride in cab.ride_history}
            cab.quotation_history = [rides.get(ride.ride_id, ride) for ride in cab.quotation_history]
            ongoing = states["Cab_ongoing"]
            cab.on_going_ride = rides.get(ongoing["ride_id"]) if ongoing else None
            if ongoing and (cab.on_going_ride is None or plain(cab.on_going_ride) != plain(ongoing)):
                raise ValueError("Ongoing ride missing from ride history")
            if states.get("System"):
                from are.simulation.apps.system import WaitForNotificationTimeout
                self.apps["System"].wait_for_notification_timeout = WaitForNotificationTimeout(
                    time_created=states["System"]["time_created"], timeout=states["System"]["timeout"])
            for key, value in states["City_runtime"].items():
                setattr(self.apps["City"], key, value)
            self.env.notification_system.message_queue = MessageQueue()
            if "Notifications" not in states:
                self.restoration_adjustments.append({"app": "Notifications", "reason": "Legacy checkpoint omitted native queue",
                    "fallback": "Empty queue; unavailable historical notifications cannot be recovered"})
            for row in states.get("Notifications", []):
                self.env.notification_system.message_queue.put(Message(
                    message_type=MessageType(row["message_type"]), message=row["message"],
                    timestamp=row["timestamp"],
                    attachments=[Attachment.model_validate(v) for v in row["attachments"]]))
            for path, value in states["Files"].items():
                destination = self._path(path)
                if isinstance(value, dict) and value.get("directory"):
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(value)
        for name, app in self.apps.items():
            if name in snapshot['rng']:
                app.rng.setstate(tuples(snapshot["rng"][name]))

    def close(self):
        for stream in self.handles.values():
            stream.close()
        self.handles.clear()
        # Only disposable runtime sandboxes are removed; saved snapshots include
        # complete binary content and remain append-only run artifacts.
        self.scratch.cleanup()
