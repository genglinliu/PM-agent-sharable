"""Loopback transport with an optional explicit HTTPS tunnel origin."""
import hmac
import json
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from prospective_control.personal_world.audit import save_json
from .session import HumanSession


class WorkspaceManager:
    def __init__(self, repo, key_file, model="gpt-6-luna", input_origin="human_browser", harness="prospective", discovery_config=None,
                 resource_config=None, workspace_root=None, finance_config=None, memory_mode=None, finance_defaults=None):
        self.repo, self.key_file, self.model = Path(repo), Path(key_file), model
        self.discovery_config = discovery_config
        self.resource_config = resource_config
        self.finance_config = finance_config
        self.finance_defaults = finance_defaults
        self.memory_mode = memory_mode
        self.input_origin = input_origin
        self.harness = harness
        self.root = Path(workspace_root) if workspace_root is not None else self.repo / "data/human_workspaces"
        self.root.mkdir(parents=True, exist_ok=True)
        self.active = None
        self.lock = threading.RLock()

    def listing(self):
        return [json.loads(p.read_text()) for p in sorted(self.root.glob("*/profile.json"))]

    def open(self, data):
        with self.lock:
            if data.get("mode") not in {"real", "simulated"}:
                raise ValueError("Choose real or simulated time before opening a workspace")
            key = data.get("id")
            if key and (not isinstance(key, str) or not key.isalnum() or not (self.root / key / "profile.json").is_file()):
                raise ValueError("Unknown workspace ID")
            if self.active:
                self.active.close()
                self.active = None
            if key:
                workspace = self.root / key
                profile = json.loads((workspace / "profile.json").read_text())
            else:
                profile = {"id": uuid.uuid4().hex, "name": data.get("name", "User").strip() or "User",
                           "email": data.get("email", "user@sim.local").strip() or "user@sim.local", "seed": 0,
                           "setup": "default_v1"}
                workspace = self.root / profile["id"]
                workspace.mkdir(exist_ok=False)
                save_json(workspace / "profile.json", profile)
            output_root = self.repo / "outputs/RQ2/human_workspace"
            before = set(output_root.glob("*"))
            session = None
            try:
                session = HumanSession(self.repo, workspace, profile, data["mode"], self.key_file, self.model,
                                       input_origin=self.input_origin, harness=self.harness, discovery_config=self.discovery_config,
                                       resource_config=self.resource_config, finance_config=self.finance_config, memory_mode=self.memory_mode,
                                       finance_defaults=self.finance_defaults)
                if profile.get("setup") == "default_v1" and not session.default_setup:
                    from .setup import initialize
                    initialize(session)
            except Exception as exc:
                if session is not None:
                    session.close()
                for directory in set(output_root.glob("*")) - before:
                    if directory.is_dir():
                        save_json(directory / "status.json", {"status": "failed_initialization", "error": str(exc),
                            "input_origin": self.input_origin})
                raise
            self.active = session
            session.start_thread()
            return session.view()

    def close(self):
        with self.lock:
            if self.active:
                self.active.close()
                self.active = None


def serve(manager, port=8765, public_origin=None):
    if public_origin is not None:
        public_origin = public_origin.rstrip("/")
        parsed = urlsplit(public_origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("Public origin must be an HTTPS origin without a path or credentials")
    token = secrets.token_urlsafe(32)
    web = Path(__file__).parent / "web"
    assets = {"/memory.js": "text/javascript", "/memory.css": "text/css", "/finance.css": "text/css", "/finance-chart.js": "text/javascript", "/finance.js": "text/javascript", "/app.js": "text/javascript", "/app.css": "text/css",
              "/manifest.webmanifest": "application/manifest+json", "/icon.svg": "image/svg+xml",
              "/icon-180.png": "image/png", "/icon-192.png": "image/png", "/icon-512.png": "image/png"}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, value, content_type="application/json"):
            body = value if isinstance(value, bytes) else (value.encode() if isinstance(value, str)
                    else json.dumps(value, ensure_ascii=False).encode())
            self.send_response(code)
            charset = "; charset=utf-8" if not content_type.startswith("image/") else ""
            self.send_header("Content-Type", content_type + charset)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def valid(self, api=True):
            expected = {f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}
            origins = {f"http://{host}" for host in expected}
            if public_origin:
                expected.add(urlsplit(public_origin).netloc)
                origins.add(public_origin)
            if self.headers.get("Host") not in expected:
                self.send(403, {"error": "Loopback host required"})
                return False
            origin = self.headers.get("Origin")
            if origin and origin not in origins:
                self.send(403, {"error": "Cross-origin access denied"})
                return False
            if api and not hmac.compare_digest(self.headers.get("X-Workspace-Token", ""), token):
                self.send(403, {"error": "Workspace browser token required"})
                return False
            return True

        def do_GET(self):
            if self.path == "/":
                if self.valid(False):
                    self.send(200, (web / "index.html").read_text().replace("__BROWSER_TOKEN__", token), "text/html")
                return
            if self.path in assets:
                if self.valid(False):
                    self.send(200, (web / self.path[1:]).read_bytes(), assets[self.path])
                return
            if not self.valid():
                return
            try:
                with manager.lock:
                    session = manager.active
                    expected = self.headers.get("X-Workspace-Run")
                    if expected and (session is None or expected != str(session.directory.relative_to(manager.repo))):
                        raise ValueError("Workspace changed; reopen the page before continuing")
                    if self.path == "/api/workspaces":
                        self.send(200, manager.listing())
                    elif self.path == "/api/state":
                        if session:
                            with session.lock:
                                self.send(200, session.view())
                        else:
                            self.send(200, None)
                    elif urlsplit(self.path).path == '/api/finance/history':
                        if session is None or not expected or not session.world.finance:
                            raise ValueError('Open a financial workspace before viewing its chart')
                        symbol = parse_qs(urlsplit(self.path).query).get('symbol', [''])[0].strip().upper()
                        interval = parse_qs(urlsplit(self.path).query).get('interval', ['1d'])[0]
                        if interval not in {'1d', '15m'}:
                            raise ValueError('Choose 1d or 15m history')
                        if symbol not in session.finance_config.get('symbols', []):
                            raise ValueError('Symbol is outside this workspace market coverage')
                        with session.lock:
                            cause = session.input_event('human.market_chart_view', {'symbol': symbol, 'interval': interval})
                            result = session.tool('user', 'MarketData.get_history', {'symbol': symbol, 'limit': 1000, 'interval': interval}, cause)
                            session.checkpoint()
                            self.send(200, session.audit.index[result]['data']['result'])
                    elif urlsplit(self.path).path == '/api/explanation':
                        if session is None or not expected:
                            raise ValueError('Open the current workspace before viewing an explanation')
                        identity = parse_qs(urlsplit(self.path).query).get('event_id', [''])[0]
                        from .explanations import explain
                        with session.lock:
                            result = explain(session, identity)
                            session.audit.append('user', 'human.explanation_view', {'target': identity}, (identity,), ('user',))
                            session.checkpoint()
                            self.send(200, result)
                    elif self.path == "/api/audit":
                        if session is None or not expected:
                            raise ValueError("Open the workspace before exporting its audit")
                        with session.lock:
                            cause = session.input_event("human.trace_export", {})
                            session.audit.append("user", "developer.debug_view", {
                                "reason": "full trace export includes private internals and future configuration",
                                "contaminates_blind_user_evidence": True}, (cause,))
                            session.checkpoint()
                            self.send(200, {"run": str(session.directory.relative_to(manager.repo)),
                                "records": list(session.audit.index.values()), "export_event": cause,
                                "current_segment_integrity": session.audit.verify(),
                                "parent_runs": session.runs[:-1],
                                "format": "ordered original event records; sequence/hash chains are per run segment"})
                    else:
                        self.send(404, {"error": "Unknown route"})
            except Exception as exc:
                self.send(400, {"error": str(exc)})

        def do_POST(self):
            if not self.valid():
                return
            captured = None
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 64 * 1024 * 1024:
                    raise ValueError("JSON request must be 1 byte to 64 MiB")
                data = json.loads(self.rfile.read(size))
                with manager.lock:
                    if self.path == "/api/open":
                        result = manager.open(data)
                    else:
                        session = manager.active
                        if session is None or data.get("expected_run") != str(session.directory.relative_to(manager.repo)):
                            raise ValueError("Workspace changed; reopen the page before continuing")
                        captured = session
                        if self.path == "/api/close":
                            manager.close()
                            result = None
                        elif self.path.startswith("/api/command/"):
                            result = session.command(self.path.rsplit("/", 1)[-1], data)
                        else:
                            raise ValueError("Unknown route")
                self.send(200, result)
            except Exception as exc:
                with manager.lock:
                    if captured is not None and manager.active is captured and not captured.stopping.is_set():
                        with captured.lock:
                            captured.audit.append("runner", "human.command_rejected", {"error": str(exc), "route": self.path})
                            captured.checkpoint()
                self.send(400, {"error": str(exc)})
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Human workspace: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        manager.close()
        server.server_close()
