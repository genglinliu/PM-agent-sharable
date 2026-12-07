"""Native Nanobot tool services only; no policy model runs in this container."""
import asyncio
from contextlib import AsyncExitStack
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from nanobot.agent.tools.filesystem import ReadFileTool, WriteFileTool, EditFileTool, ListDirTool
from nanobot.agent.tools.shell import ExecTool
from nanobot.agent.tools.web import WebFetchTool, WebSearchTool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.tools.mcp import connect_mcp_servers


async def main():
    request = json.load(sys.stdin)
    registry, workspace = ToolRegistry(), Path('/workspace')
    for kind in (ReadFileTool, WriteFileTool, EditFileTool, ListDirTool):
        registry.register(kind(workspace=workspace, allowed_dir=workspace))
    registry.register(ExecTool(timeout=60, working_dir=str(workspace), restrict_to_workspace=True))
    registry.register(WebFetchTool())
    registry.register(WebSearchTool())
    async with AsyncExitStack() as stack:
        await connect_mcp_servers({'appworld': SimpleNamespace(command='', url='http://world:10000/mcp',
            headers={}, trust_env=False, tool_timeout=60)}, registry, stack)
        if not any(name.startswith('mcp_appworld_') for name in registry.tool_names):
            raise RuntimeError('Native AppWorld MCP tools are unavailable')
        if request['kind'] == 'catalog':
            result = registry.get_definitions()
        else:
            result = await registry.execute(request['name'], request['arguments'])
        print(json.dumps({'result': result}, ensure_ascii=False), flush=True)


if __name__ == '__main__': asyncio.run(main())
