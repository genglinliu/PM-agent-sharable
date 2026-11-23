"""Pi-Bench public tools: the benchmark's own Nanobot tool implementations behind the core port."""
import asyncio
import threading
import time
from contextlib import AsyncExitStack
from types import SimpleNamespace

from prospective_control.runtime.schema import inline_definitions

# Native workspace tools that only observe; every other workspace tool can change state.
READ_ONLY_TOOLS = {'read_file', 'list_dir', 'web_search', 'web_fetch'}
# AppWorld API names are "<app>__<verb>_<object>"; these verbs only read application state.
# login only returns an access token; it changes no application data, so it must not invalidate
# the evidence the core gathered before it.
READ_VERBS = ('show', 'search', 'get', 'list', 'view', 'find', 'check', 'lookup', 'query', 'read', 'login')


def is_write(name):
    """Classify a native tool from its public name; unknown tools are treated as writes."""
    if name in READ_ONLY_TOOLS:
        return False
    operation = name.rsplit('__', 1)[-1]
    return not (name.startswith('mcp_') and operation.startswith(READ_VERBS))


class ToolHost:
    """Owns the native tool registry and the event loop its async tools and MCP session need."""

    def __init__(self, workspace, *, exec_timeout=60, brave_api_key='', restrict_to_workspace=True,
                 mcp_url=None, mcp_tool_timeout=60):
        from nanobot.agent.tools.filesystem import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
        from nanobot.agent.tools.registry import ToolRegistry
        from nanobot.agent.tools.shell import ExecTool
        from nanobot.agent.tools.web import WebFetchTool, WebSearchTool
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.registry, self.stack = ToolRegistry(), None
        allowed = workspace if restrict_to_workspace else None
        for cls in (ReadFileTool, WriteFileTool, EditFileTool, ListDirTool):
            self.registry.register(cls(workspace=workspace, allowed_dir=allowed))
        self.registry.register(ExecTool(working_dir=str(workspace), timeout=exec_timeout,
                                        restrict_to_workspace=restrict_to_workspace))
        self.registry.register(WebSearchTool(api_key=brave_api_key))
        self.registry.register(WebFetchTool())
        if mcp_url:
            self.call(self._connect(mcp_url, mcp_tool_timeout), timeout=180)

    async def _connect(self, url, tool_timeout):
        from nanobot.agent.tools.mcp import connect_mcp_servers
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        server = SimpleNamespace(command='', args=[], env=None, url=url,
                                 headers={'Accept': 'application/json'}, trust_env=False,
                                 tool_timeout=tool_timeout)
        before = len(self.registry)
        await connect_mcp_servers({'appworld': server}, self.registry, self.stack)
        if len(self.registry) == before:
            raise RuntimeError('AppWorld MCP server exposed no tools at ' + url)

    def call(self, coroutine, timeout=None):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def execute(self, name, arguments, timeout=900):
        return self.call(self.registry.execute(name, arguments), timeout=timeout)

    def close(self):
        if self.stack is not None:
            try:
                self.call(self.stack.aclose(), timeout=30)
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)


class PiEnvironment:
    """Core environment port over the native tools; records each turn's calls and messages."""

    def __init__(self, host):
        self.host = host
        self.capabilities = []
        for definition in host.registry.get_definitions():
            function = definition['function']
            name = function['name']
            self.capabilities.append({'name': name,
                'app': 'AppWorld' if name.startswith('mcp_') else 'Workspace',
                'description': function.get('description') or name,
                'arguments': inline_definitions(function.get('parameters') or {'type': 'object', 'properties': {}}),
                'write': is_write(name), 'requires_permission': False, 'confirmation_policy': 'none',
                'native_roles': ['app'], 'permission_target': '*'})
        self.steps, self.outbox = [], []

    def begin_turn(self):
        self.steps, self.outbox = [], []

    def now(self):
        # Pi-Bench has no simulated clock; sessions run in wall-clock order.
        return time.time()

    def catalog(self, actor):
        return self.capabilities

    def execute(self, name, arguments, actor):
        result = self.host.execute(name, arguments)
        self.steps.append({'name': name, 'arguments': arguments, 'result': result})
        return result

    def send_message(self, text):
        self.outbox.append(text)
        return {'status': 'queued_for_native_channel', 'index': len(self.outbox)}
