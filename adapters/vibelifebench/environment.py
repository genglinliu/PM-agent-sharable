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
import time
from contextlib import AsyncExitStack
from urllib.parse import urlsplit, urlunsplit

from prospective_control.runtime.schema import inline_definitions

# The OpenClaw baseline's workspace root; rubrics read this root first.
WORKSPACE_ROOT = '/terrarium/openclaw/workspace'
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
MAX_RESULT_CHARS = 60_000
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
    """Benchmark time: the latest event's timestamp plus wall time elapsed since it arrived.

    Never moves backwards; an event without a timestamp keeps the previous time running.
    """

    def __init__(self, wall=time.time):
        self.wall, self.base, self.started = wall, None, wall()

    def deliver(self, text):
        stamp = event_timestamp(text)
        current = self()
        if stamp is not None:
            self.base, self.started = max(stamp, current) if self.base is not None else stamp, self.wall()

    def __call__(self):
        if self.base is None:
            return self.wall()
        return self.base + (self.wall() - self.started)


def is_read_only(tool_name, annotations=None):
    """Prefer the server's own readOnlyHint; else classify by the leading verb."""
    hint = getattr(annotations, 'readOnlyHint', None) if annotations is not None else None
    if hint is not None:
        return bool(hint)
    # Notion-style names such as "API-retrieve-a-page" carry the verb after the prefix.
    words = tool_name.replace('-', '_').casefold().split('_')
    words = [w for w in words if w and w != 'api']
    return bool(words) and words[0].startswith(READ_VERBS)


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
    if isinstance(structured, dict) and 'result' in structured:
        value = structured['result']
    else:
        value = '\n'.join(getattr(block, 'text', '') or '' for block in getattr(result, 'content', None) or [])
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if getattr(result, 'isError', False):
        raise RuntimeError(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    return value


def host_url(url, port_lookup):
    """Rewrite a docker-network MCP URL to the host-mapped address the runner can reach."""
    parts = urlsplit(url)
    host, port = port_lookup(parts.hostname, parts.port or 80)
    return urlunsplit((parts.scheme, f'{host}:{port}', parts.path, parts.query, parts.fragment))


def docker_port_lookup(container_name, port):
    """Host address of a Terrarium sandbox port (ports bind to 127.0.0.1 on the host)."""
    import docker
    container = docker.from_env().containers.get(container_name)
    mapping = (container.ports.get(f'{port}/tcp') or [None])[0]
    if not mapping:
        raise RuntimeError(f'Port {port} is not mapped for {container_name}')
    return mapping['HostIp'] or '127.0.0.1', int(mapping['HostPort'])


class McpHost:
    """Owns one event loop and a persistent session per mock MCP service."""

    def __init__(self, servers, port_lookup=docker_port_lookup, timeout=120):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.timeout, self.sessions, self.tools, self.stack = timeout, {}, [], None
        self.urls = {name: host_url(url, port_lookup) for name, url in servers.items()}
        self.call(self._connect(), timeout=300)

    def call(self, coroutine, timeout=None):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout or self.timeout)

    async def _connect(self):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        for name, url in self.urls.items():
            read, write, _ = await self.stack.enter_async_context(streamablehttp_client(url))
            session = await self.stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self.sessions[name] = session
            listed = await session.list_tools()
            for tool in listed.tools:
                self.tools.append((name, tool))

    async def _call(self, server, tool, arguments):
        return await self.sessions[server].call_tool(tool, arguments)

    def execute(self, server, tool, arguments):
        return mcp_text(self.call(self._call(server, tool, arguments)))

    def close(self):
        if self.stack is not None:
            try:
                self.call(self.stack.aclose(), timeout=30)
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)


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

    def __init__(self, workspace, mcp_host, clock=time.time):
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
        # Same clock the OpenClaw baseline sees: host wall-clock time. Event messages carry
        # the benchmark's own timestamps as text.
        return self.clock()

    def catalog(self, actor):
        return self.capabilities

    def _read(self, path):
        value = self.workspace.fs.read_file(path)
        return value.decode('utf-8', errors='replace') if isinstance(value, (bytes, bytearray)) else str(value)

    def _file(self, name, arguments):
        path = resolve_path(arguments.get('path'))
        if name == 'Workspace.read_file':
            text = self._read(path)
            return {'path': path, 'content': text[:MAX_RESULT_CHARS], 'truncated': len(text) > MAX_RESULT_CHARS}
        if name == 'Workspace.list_dir':
            result = self.workspace.shell.exec(f'ls -la -- {shlex.quote(path)}')
            if result.exit_code != 0:
                raise FileNotFoundError(result.stderr or path)
            return {'path': path, 'listing': result.stdout}
        content = arguments.get('content')
        if not isinstance(content, str):
            raise ValueError('content must be a string')
        if name == 'Workspace.append_file':
            try:
                content = self._read(path) + content
            except Exception:
                pass
        self.workspace.shell.exec(f'mkdir -p -- {shlex.quote(posixpath.dirname(path))}')
        self.workspace.fs.write_file(path, content.encode('utf-8'))
        return {'path': path, 'bytes': len(content.encode('utf-8'))}

    def execute(self, name, arguments, actor):
        key = (name, json.dumps(arguments, sort_keys=True, ensure_ascii=False))
        if self.writes.get(name, True):
            # Any write may change what a read returns; later reads go to the service again.
            self.read_cache = {}
        elif key in self.read_cache:
            # The same read within one delivery returns the recorded result without a service call.
            result = {'repeated_read': 'This identical read was already made for this event; '
                      'its result is repeated here. Use it instead of reading again.',
                      'result': self.read_cache[key]}
            self.steps.append({'name': name, 'arguments': arguments, 'result': result})
            return result
        if name.startswith('Workspace.'):
            result = self._file(name, arguments)
        else:
            server, tool = self.routes[name]
            result = self.mcp.execute(server, tool, arguments)
            if isinstance(result, str) and len(result) > MAX_RESULT_CHARS:
                result = result[:MAX_RESULT_CHARS] + '\n[TRUNCATED]'
        if not self.writes.get(name, True):
            self.read_cache[key] = result
        self.steps.append({'name': name, 'arguments': arguments, 'result': result})
        return result

    def send_message(self, text):
        self.outbox.append(text)
        return {'status': 'queued_for_native_channel', 'index': len(self.outbox)}

    def bootstrap_files(self):
        """Public persona/instruction files OpenClaw would load from its workspace root."""
        files = {}
        for name in BOOTSTRAP_FILES:
            try:
                text = self._read(f'{WORKSPACE_ROOT}/{name}')
            except Exception:
                continue
            if text.strip():
                files[name] = text[:20_000]
        return files
