"""VibeLifeBench public tools behind the core Environment port.

Business tools are the task's own mock MCP services; file tools operate on the
Terrarium workspace container. No task module, rubric, event schedule or
evaluator state crosses this port.
"""
import asyncio
import json
import posixpath
import re
import shlex
import threading
from concurrent.futures import Future
from contextlib import AsyncExitStack
from urllib.parse import urlsplit, urlunsplit

from prospective_control.runtime.schema import inline_definitions

# The OpenClaw baseline's workspace root; rubrics read this root first.
WORKSPACE_ROOT = '/terrarium/openclaw/workspace'
DEFAULT_CONTEXT_BUDGET = 96000
# Some tasks upload their files only to /workspace; both roots are public to the agent.
ALLOWED_ROOTS = (WORKSPACE_ROOT, '/workspace')
# Files OpenClaw loads into its own system prompt from its workspace root. The core
# receives the same public files so both agents start from the same information.
BOOTSTRAP_FILES = ('AGENTS.md', 'SOUL.md', 'TOOLS.md', 'IDENTITY.md', 'USER.md', 'HEARTBEAT.md',
                   'BOOTSTRAP.md', 'MEMORY.md')
# MCP tool verbs that only observe service state; anything else is treated as a write.
READ_VERBS = ('get', 'list', 'search', 'read', 'query', 'find', 'check', 'lookup', 'view', 'show',
              'retrieve', 'fetch', 'describe', 'estimate', 'quote', 'compare', 'calculate', 'track',
              'directions', 'forecast', 'status')
# Rendered event headers carry the benchmark time, e.g. "[... @ 2026-07-24 09:10:00+08:00]".
EVENT_TIME = re.compile(r'@ (\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2}|Z)?)')


def event_timestamp(text):
    """Unix time from the first line of a rendered event, or None when it has no time."""
    from datetime import datetime, timezone
    match = EVENT_TIME.search((text or '').split('\n', 1)[0])
    if not match:
        return None
    value = datetime.fromisoformat(match.group(1).replace('Z', '+00:00'))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


class EventClock:
    """Hold the public event time constant while the agent handles that event."""

    def __init__(self):
        self.stamp = None

    def deliver(self, text):
        stamp = event_timestamp(text)
        if stamp is None:
            raise ValueError('VibeLifeBench event has no public timestamp')
        self.stamp = stamp if self.stamp is None else max(self.stamp, stamp)

    def __call__(self):
        if self.stamp is None:
            raise RuntimeError('VibeLifeBench has not delivered an event')
        return self.stamp


def is_read_only(tool_name, annotations=None):
    """Prefer the server's own readOnlyHint; else classify by the leading verb."""
    hint = getattr(annotations, 'readOnlyHint', None) if annotations is not None else None
    if hint is not None:
        return bool(hint)
    # Notion-style names such as "API-retrieve-a-page" carry the verb after the prefix.
    words = tool_name.replace('-', '_').casefold().split('_')
    words = [w for w in words if w and w != 'api']
    return bool(words) and words[0] in READ_VERBS


def resolve_path(path):
    """Map a relative or absolute public path to an allowed workspace path."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError('path must be a nonempty string')
    path = path.strip()
    joined = posixpath.normpath(path if path.startswith('/') else posixpath.join(WORKSPACE_ROOT, path))
    if not any(joined == root or joined.startswith(root + '/') for root in ALLOWED_ROOTS):
        raise PermissionError(f'Path outside the workspace: {path}')
    return joined


def mcp_text(result):
    """Decode an MCP CallToolResult into JSON-compatible data, keeping server errors."""
    structured = getattr(result, 'structuredContent', None)
    if isinstance(structured, dict):
        value = structured.get('result', structured)
    else:
        value = '\n'.join(getattr(block, 'text', '') or '' for block in getattr(result, 'content', None) or [])
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if getattr(result, 'isError', False):
        return {'status': 'error', 'error': value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}
    return value


def host_url(url, port_lookup):
    """Rewrite a docker-network MCP URL to the host-mapped address the runner can reach."""
    parts = urlsplit(url)
    host, port = port_lookup(parts.hostname, parts.port or 80)
    return urlunsplit((parts.scheme, f'{host}:{port}', parts.path, parts.query, parts.fragment))


def docker_port_lookup(container_name, port):
    """Host address of a Terrarium sandbox port (ports bind to 127.0.0.1 on the host)."""
    import docker
    client = docker.from_env()
    try:
        container = client.containers.get(container_name)
        mapping = (container.ports.get(f'{port}/tcp') or [None])[0]
    finally:
        client.close()
    if not mapping:
        raise RuntimeError(f'Port {port} is not mapped for {container_name}')
    return mapping['HostIp'] or '127.0.0.1', int(mapping['HostPort'])


class McpHost:
    """Own one persistent MCP connection per service, confined to its loop."""

    def __init__(self, servers, port_lookup=docker_port_lookup, timeout=120):
        self.urls = {name: host_url(url, port_lookup) for name, url in servers.items()}
        self.timeout, self.sessions, self.tools = timeout, {}, []
        self.ready = Future()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        try:
            self.ready.result(timeout=300)
        except BaseException:
            self.close()
            raise

    def _run(self):
        try:
            self.loop.run_until_complete(self._lifetime())
        except BaseException as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
        finally:
            self.loop.close()

    async def _lifetime(self):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        self.owner = asyncio.current_task()
        self.stop = asyncio.Event()
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(280):
                for name, url in self.urls.items():
                    read, write, _ = await stack.enter_async_context(streamable_http_client(url))
                    session = await stack.enter_async_context(ClientSession(read, write))
                    await session.initialize()
                    self.sessions[name] = session
                    cursor = None
                    while True:
                        page = await session.list_tools(cursor=cursor)
                        self.tools.extend((name, tool) for tool in page.tools)
                        cursor = page.nextCursor
                        if not cursor:
                            break
            self.ready.set_result(None)
            await self.stop.wait()

    def execute(self, server, tool, arguments):
        pending = asyncio.run_coroutine_threadsafe(
            self.sessions[server].call_tool(tool, arguments), self.loop,
        )
        try:
            return mcp_text(pending.result(timeout=self.timeout))
        except TimeoutError:
            pending.cancel()
            raise

    def close(self):
        if self.thread.is_alive() and not self.loop.is_closed():
            try:
                callback = self.stop.set if self.ready.done() else self.owner.cancel
                self.loop.call_soon_threadsafe(callback)
            except RuntimeError:
                if not self.loop.is_closed():
                    raise
            self.thread.join(timeout=30)


def file_capabilities():
    path = {'type': 'string', 'description': f'Relative to {WORKSPACE_ROOT}, or absolute under '
            + ' or '.join(ALLOWED_ROOTS)}
    rows = [
        ('Workspace.read_file', 'Read a text file from the workspace.', {'path': path}, ['path'], False),
        ('Workspace.list_dir', 'List files and directories in a workspace directory.', {'path': path}, ['path'], False),
        ('Workspace.write_file', 'Create or overwrite a workspace text file with the complete content.',
         {'path': path, 'content': {'type': 'string'}}, ['path', 'content'], True),
        ('Workspace.append_file', 'Append text to a workspace file, creating it when missing.',
         {'path': path, 'content': {'type': 'string'}}, ['path', 'content'], True),
    ]
    return [{'name': name, 'app': 'Workspace', 'description': description,
             'arguments': {'type': 'object', 'properties': props, 'required': required, 'additionalProperties': False},
             'write': write, 'requires_permission': False, 'confirmation_policy': 'none',
             'native_roles': ['app'], 'permission_target': '*'} for name, description, props, required, write in rows]


class VibeLifeEnvironment:
    """Core environment port; records each delivery's native tool calls and messages."""

    def __init__(self, workspace, mcp_host, clock):
        self.workspace, self.mcp, self.clock = workspace, mcp_host, clock
        self.capabilities, self.routes = file_capabilities(), {}
        for server, tool in mcp_host.tools:
            # Same "<server>__<tool>" names OpenClaw exposes, so native trace checks apply unchanged.
            name = f'{server}__{tool.name}'
            self.routes[name] = (server, tool.name)
            self.capabilities.append({'name': name, 'app': server,
                'description': tool.description or name,
                'arguments': inline_definitions(tool.inputSchema or {'type': 'object', 'properties': {}}),
                'write': not is_read_only(tool.name, getattr(tool, 'annotations', None)),
                'requires_permission': False, 'confirmation_policy': 'none',
                'native_roles': ['app'], 'permission_target': '*'})
        self.writes = {c['name']: c['write'] for c in self.capabilities}
        self.steps, self.outbox, self.read_cache = [], [], {}

    def begin_turn(self):
        self.steps, self.outbox, self.read_cache = [], [], {}

    def now(self):
        return self.clock()

    def catalog(self, actor):
        return self.capabilities

    def _read(self, path):
        value = self.workspace.fs.read_file(path)
        return value.decode('utf-8', errors='replace') if isinstance(value, (bytes, bytearray)) else str(value)

    def _run_shell(self, command):
        result = self.workspace.shell.exec(command)
        if result.exit_code:
            raise OSError(result.stderr or f'Workspace operation failed ({result.exit_code})')
        return result.stdout

    def _public_path(self, requested):
        lexical = resolve_path(requested)
        # Resolve symlinks inside the workspace container before accessing the file.
        # These tools cannot create symlinks and the container has no agent shell.
        canonical = self._run_shell(f'realpath -m -- {shlex.quote(lexical)}').rstrip('\n')
        try:
            return resolve_path(canonical)
        except PermissionError:
            raise PermissionError('Path resolves outside the public workspace') from None

    def _file(self, name, arguments):
        path = self._public_path(arguments.get('path'))
        if name == 'Workspace.read_file':
            return {'path': path, 'content': self._read(path)}
        if name == 'Workspace.list_dir':
            return {'path': path, 'listing': self._run_shell(f'ls -la -- {shlex.quote(path)}')}
        content = arguments.get('content')
        if not isinstance(content, str):
            raise ValueError('content must be a string')
        if name == 'Workspace.append_file':
            exists = self._run_shell(f'if test -e {shlex.quote(path)}; then echo yes; fi')
            if exists.strip() == 'yes':
                content = self._read(path) + content
        self._run_shell(f'mkdir -p -- {shlex.quote(posixpath.dirname(path))}')
        encoded = content.encode('utf-8')
        self.workspace.fs.write_file(path, encoded)
        return {'path': path, 'bytes': len(encoded)}

    def execute(self, name, arguments, actor):
        step = {'name': name, 'arguments': arguments}
        self.steps.append(step)
        try:
            if name in self.routes:
                server, tool = self.routes[name]
                result = self.mcp.execute(server, tool, arguments)
            else:
                result = self._file(name, arguments)
        except Exception as exc:
            step['result'] = {'status': 'error', 'error': str(exc)}
            raise
        step['result'] = result
        return result

    def send_message(self, text):
        self.outbox.append(text)
        return {'status': 'queued_for_native_channel', 'index': len(self.outbox)}

    def bootstrap_files(self):
        """Public persona/instruction files OpenClaw would load from its workspace root."""
        files = {}
        for name in BOOTSTRAP_FILES:
            try:
                text = self._read(self._public_path(f'{WORKSPACE_ROOT}/{name}'))
            except Exception:
                continue
            if text.strip():
                files[name] = text[:20_000]
        return files
