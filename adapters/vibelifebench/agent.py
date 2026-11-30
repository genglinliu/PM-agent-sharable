"""Terrarium agent that runs the shared core in place of OpenClaw.

Terrarium calls ``act(instruction)`` once per delivered event. Each call delivers the
rendered event to the core, services ready decisions, and returns the native message
list (tool calls and the visible reply) that the task's trace and response checks read.
"""
import json
import shutil
import uuid
from pathlib import Path

from loguru import logger
from terrarium.agent.base import BaseAgent
from terrarium.models.result import ActResult
from terrarium.models.trajectory import (Message, TextBlock, ToolResultBlock, ToolUseBlock, Trajectory,
                                         TrajectoryMetrics)

from adapters.vibelifebench.environment import WORKSPACE_ROOT, EventClock, McpHost, VibeLifeEnvironment
from prospective_control.personal_world.model import Model
from prospective_control.runtime.core import CoreAgent

# Same workspace container image as the OpenClaw baseline; here it only stores files.
WORKSPACE_IMAGE = 'terrarium/openclaw:latest'
PROTOCOL = (
    'You assist one user over a multi-week period. Each delivered event is a user message, a '
    'notification or a world event; its header gives the sender or source and the event time. '
    'Your messages are your visible replies to that event. Finish the work with tools within '
    'this event; you are not called again until the next event arrives. Service tools operate the user\'s accounts and records. '
    f'Workspace tools read and write files under {WORKSPACE_ROOT} (relative paths resolve there); '
    'user-provided files are in that directory or /workspace.')


class ProspectiveCoreAgent(BaseAgent):

    def __init__(self, model, key_file, core_root, reasoning_effort='high', max_calls=10000,
                 max_tokens=400_000_000, max_decisions=60, evidence_window=10, retained_read_limit=8, max_output_tokens=4000, provider_order=None,
                 stop_after_message=False, clock='event', transport='json_schema'):
        self._model, self._key_file = model, Path(key_file)
        # Pinned OpenRouter providers, without fallback, so every call uses a recorded endpoint.
        self._provider_routing = {'order': list(provider_order), 'allow_fallbacks': False} if provider_order else None
        self._core_dir = Path(core_root) / uuid.uuid4().hex
        self._reasoning_effort, self._max_calls, self._max_tokens = reasoning_effort, max_calls, max_tokens
        self._max_decisions, self._evidence_window = max_decisions, evidence_window
        self._retained_read_limit = retained_read_limit
        self._max_output_tokens = max_output_tokens
        # False: keep servicing ready decisions (e.g. pending tool results) after a message;
        # the benchmark only calls the agent on events, so work deferred past a message is lost.
        self._stop_after_message = stop_after_message
        if transport not in {'json_schema', 'tools'}:
            raise ValueError(f'Unknown transport {transport}')
        # 'tools': each decision is one native tool call; 'json_schema': one strict JSON object.
        self._transport = transport
        if clock not in {'event', 'wall'}:
            raise ValueError(f'Unknown clock {clock}')
        # 'event': core time follows the timestamp in each rendered event header; 'wall': host time.
        self._clock = EventClock() if clock == 'event' else None
        self._workspace, self._servers = None, {}
        self._core = self._environment = self._mcp = None
        self._act_results, self._errors, self._audit_index = [], [], 0

    @staticmethod
    def name():
        return 'prospective_core'

    def version(self):
        return 'core-v16-protocol17'

    @classmethod
    def workspace_config(cls):
        return {'image': {'name': WORKSPACE_IMAGE}}

    def setup(self, workspace, conn_info):
        self._workspace = workspace
        # Same root the OpenClaw agent creates in setup; tasks upload their files under it.
        workspace.shell.exec('mkdir -p /terrarium/openclaw && chmod 1777 /terrarium/openclaw', user='root')

    def add_mcp_server(self, config):
        if config.transport != 'streamable-http':
            raise ValueError(f'Unsupported MCP transport {config.transport}')
        self._servers[config.name] = config.url

    def _start(self):
        """Build the core after the task has registered every service and uploaded files."""
        self._mcp = McpHost(self._servers)
        self._environment = VibeLifeEnvironment(self._workspace, self._mcp, **({'clock': self._clock} if self._clock else {}))
        def model_factory(*args, **kwargs):
            model = Model(*args, reasoning_effort=self._reasoning_effort, **kwargs)
            model.client.provider_routing = self._provider_routing
            model.transport = self._transport
            return model
        self._core = CoreAgent(self._core_dir, self._environment, self._key_file, self._model,
            max_calls=self._max_calls, resource_limits={'max_tokens': self._max_tokens},
            model_factory=model_factory,
            public_context={'protocol': PROTOCOL, 'workspace_files': self._environment.bootstrap_files()})
        self._core.evidence_window = self._evidence_window
        self._core.retained_read_limit = self._retained_read_limit
        self._core.compact_max_output_tokens = self._max_output_tokens
        self._core_dir.joinpath('public_tools.json').write_text(json.dumps(
            [{'name': c['name'], 'write': c['write']} for c in self._environment.capabilities], indent=1))

    def _usage(self):
        """Sum model usage recorded in the audit since the previous delivery."""
        totals = {'input': 0, 'output': 0, 'cached': 0}
        records = self._core.audit.records
        for row in records[self._audit_index:]:
            if row.get('kind') != 'model.response':
                continue
            usage = row['data'].get('usage') or {}
            totals['input'] += usage.get('input_tokens') or 0
            totals['output'] += usage.get('output_tokens') or 0
            totals['cached'] += (usage.get('input_tokens_details') or {}).get('cached_tokens') or 0
        self._audit_index = len(records)
        return totals

    def act(self, instruction):
        if self._clock is not None:
            self._clock.deliver(instruction)
        if self._core is None:
            self._start()
        self._environment.begin_turn()
        index = len(self._act_results)
        self._core.observe(instruction, role='user', native_id=f'event_{index:04d}', source='vibelifebench.event')
        try:
            self._core.run_ready(max_decisions=self._max_decisions, stop_after_message=self._stop_after_message)
        except Exception as exc:
            # Record and continue; the next event is a new delivery for the same core.
            logger.warning('core delivery {} failed: {}', index, exc)
            self._errors.append({'event_index': index, 'error': str(exc)})
            self._core.error = None
        messages = [Message(role='user', content=instruction)]
        for step_index, step in enumerate(self._environment.steps):
            call_id = f'call_{index:04d}_{step_index:03d}'
            result = step['result'] if isinstance(step['result'], str) else json.dumps(step['result'], ensure_ascii=False)
            messages.append(Message(role='assistant', content=[ToolUseBlock(id=call_id, name=step['name'],
                                                                            input=step['arguments'])]))
            messages.append(Message(role='user', content=[ToolResultBlock(tool_use_id=call_id, content=result)]))
        reply = '\n\n'.join(self._environment.outbox)
        messages.append(Message(role='assistant', content=[TextBlock(text=reply)] if reply else ''))
        usage = self._usage()
        result = ActResult(messages=messages, input_tokens=usage['input'] - usage['cached'],
                           output_tokens=usage['output'], cache_read_tokens=usage['cached'])
        self._act_results.append(result)
        return result

    def get_trajectory(self):
        messages = [m for r in self._act_results for m in r.messages]
        tool_calls = sum(1 for m in messages if isinstance(m.content, list)
                         for b in m.content if isinstance(b, ToolUseBlock))
        llm_calls = sum(r.get('kind') == 'model.response' for r in self._core.audit.records) if self._core else 0
        return Trajectory(messages=messages, metrics=TrajectoryMetrics(
            total_input_tokens=sum(r.input_tokens for r in self._act_results) or None,
            total_output_tokens=sum(r.output_tokens for r in self._act_results) or None,
            total_cache_read_tokens=sum(r.cache_read_tokens for r in self._act_results) or None,
            total_llm_calls=llm_calls or None, total_tool_calls=tool_calls or None))

    def collect_logs(self, dest_dir):
        dest_dir = Path(dest_dir)
        (dest_dir / 'core_errors.json').write_text(json.dumps(self._errors, ensure_ascii=False, indent=1))
        if self._core is not None:
            self._core.checkpoint()
        if self._core_dir.exists():
            shutil.copytree(self._core_dir, dest_dir / 'core', dirs_exist_ok=True)

    def teardown(self):
        if self._core is not None:
            self._core.close()
        if self._mcp is not None:
            self._mcp.close()
