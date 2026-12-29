"""Run the shared CoreAgent for each public event delivered by Terrarium."""
import json
import os
import shutil
import uuid
from functools import partial
from pathlib import Path

from pydantic import SerializeAsAny
from terrarium.agent.base import BaseAgent
from terrarium.models.result import ActResult
from terrarium.models.trajectory import (
    Message, TextBlock, ToolResultBlock, ToolUseBlock, Trajectory, TrajectoryMetrics,
)

from adapters.vibelifebench.environment import (
    DEFAULT_CONTEXT_BUDGET, WORKSPACE_ROOT, EventClock, McpHost, VibeLifeEnvironment,
)
from prospective_control.personal_world.audit import save_json
from prospective_control.personal_world.model import Model
from prospective_control.runtime.core import CoreAgent
from prospective_control.runtime.protocol import EnvironmentProtocol

# This container only stores benchmark workspace files. No OpenClaw process runs.
WORKSPACE_IMAGE = 'python@sha256:e41613d42d4891e4930f79523f93f81bbc7632584ec65e36ab055f41a800b41e'
PROTOCOL = (
    'You assist one user over a multi-week period. The public event header names the sender '
    'or source and gives the event time. Your messages are visible replies. Use the service '
    'tools and user workspace to carry out authorized work. The host calls you on delivered '
    'events. Time in this environment advances with those events. Workspace tools accept '
    f'paths relative to {WORKSPACE_ROOT} or absolute public paths under /workspace.'
)


class NativeToolResult(Message):
    """Expose the receipt ID in the form read by VibeLifeBench's result extractor."""

    tool_call_id: str


class NativeTrajectory(Trajectory):
    messages: list[SerializeAsAny[Message]]


class VibeEventProtocol(EnvironmentProtocol):
    """Leave a decision phase after the host's per-event observation budget."""

    version = 21

    def prepare(self):
        value = super().prepare()
        used = self.s.model.calls - self.s.event_start_calls
        remaining = max(0, self.s.event_observation_decisions - used)
        self.finalizing = remaining == 0
        value['environment']['decisions_remaining_for_observation'] = remaining
        if self.finalizing:
            value['environment']['event_phase'] = (
                'Use the evidence already obtained. Perform a supported action, give the answer or explain '
                'what cannot yet be established. Quietly wait if this event requires no action or reply.'
            )
        return value

    def make_schema(self):
        schema = super().make_schema()
        if self.finalizing:
            operations = schema['properties']['operation']
            operations['anyOf'] = [option for option in operations['anyOf']
                                   if option['properties']['kind']['enum'][0] not in {'read', 'inspect'}]
        return schema


class VibeEventCore(CoreAgent):
    protocol_factory = VibeEventProtocol


class ProspectiveCoreAgent(BaseAgent):
    def __init__(self, model, core_root, key_file=None, reasoning_effort='low',
                 max_calls=500, max_decisions=20, context_budget_tokens=DEFAULT_CONTEXT_BUDGET,
                 bounded_events=False, event_observation_decisions=0):
        self._model, self._key_file = model, Path(key_file or os.environ['VLB_CORE_KEY_FILE'])
        self._core_dir = Path(core_root) / uuid.uuid4().hex
        self._reasoning_effort = reasoning_effort
        self._max_calls, self._max_decisions = max_calls, max_decisions
        self._bounded_events, self._delivery_failed = bounded_events, False
        self._event_observation_decisions = event_observation_decisions
        self._context_budget_tokens = context_budget_tokens
        self._clock = EventClock()
        self._workspace, self._servers = None, {}
        self._core = self._environment = self._mcp = None
        self._act_results, self._deliveries, self._audit_index = [], [], 0

    @staticmethod
    def name():
        return 'prospective_core'

    def version(self):
        return f'core-protocol-{CoreAgent.protocol_factory.version}'

    @classmethod
    def workspace_config(cls):
        return {'image': {'name': WORKSPACE_IMAGE}}

    def setup(self, workspace, conn_info):
        self._workspace = workspace
        result = workspace.shell.exec(
            'mkdir -p /terrarium/openclaw && chmod 1777 /terrarium/openclaw', user='root',
        )
        if result.exit_code:
            raise RuntimeError(result.stderr or 'Could not initialize public workspace')

    def add_mcp_server(self, config):
        if config.transport != 'streamable-http':
            raise ValueError(f'Unsupported MCP transport {config.transport}')
        if config.name in self._servers and self._servers[config.name] != config.url:
            raise ValueError(f'Conflicting MCP registrations for {config.name}')
        self._servers[config.name] = config.url

    def _start(self):
        self._mcp = McpHost(self._servers)
        self._environment = VibeLifeEnvironment(self._workspace, self._mcp, clock=self._clock)
        protocol = PROTOCOL
        if self._bounded_events:
            protocol += (' Handle the delivered event within one bounded turn. Use observations you already have. '
                         'Avoid repeating unchanged lookups. After you have enough evidence, act or reply promptly. '
                         'If more evidence is unavailable, tell the user what remains open or wait for the next event. '
                         'A notification can be handled silently. A delivered reply ends this turn.')
        core_class = VibeEventCore if self._event_observation_decisions else CoreAgent
        self._core = core_class(
            self._core_dir, self._environment, self._key_file, self._model,
            max_calls=self._max_calls, context_budget_tokens=self._context_budget_tokens,
            model_factory=partial(Model, reasoning_effort=self._reasoning_effort),
            public_context={'protocol': protocol, 'workspace_files': self._environment.bootstrap_files()},
        )

    def _usage(self):
        totals = {'input': 0, 'output': 0, 'cached': 0}
        records = self._core.audit.records
        for row in records[self._audit_index:]:
            if row['kind'] == 'model.response':
                usage = row['data'].get('usage') or {}
                totals['input'] += usage.get('input_tokens') or 0
                totals['output'] += usage.get('output_tokens') or 0
                totals['cached'] += (usage.get('input_tokens_details') or {}).get('cached_tokens') or 0
        self._audit_index = len(records)
        return totals

    def act(self, instruction):
        self._clock.deliver(instruction)
        if self._core is None:
            self._start()
        self._environment.begin_turn()
        index = len(self._act_results)
        role = 'observation' if instruction.startswith(('[\u901a\u77e5', '[\u4e16\u754c\u4e8b\u4ef6')) else 'user'
        source_id = self._core.observe(
            instruction, role=role, native_id=f'event_{index:04d}', source='vibelifebench.event',
        )
        delivery = {'index': index, 'source_event': source_id}
        if self._bounded_events and self._delivery_failed:
            delivery.update(status='skipped_after_core_error')
        else:
            try:
                if self._event_observation_decisions:
                    self._core.event_observation_decisions = self._event_observation_decisions
                    self._core.event_start_calls = self._core.model.calls if self._core.model else 0
                state = self._core.run_ready(max_decisions=self._max_decisions,
                                             stop_after_message=self._bounded_events)
                delivery.update(status=state['status'], next_due=state.get('next_due'))
            except RuntimeError as exc:
                self._delivery_failed = True
                delivery.update(status='core_error', error=str(exc))
        self._deliveries.append(delivery)
        messages = [Message(role=role, content=instruction)]
        for step_index, step in enumerate(self._environment.steps):
            call_id = f'call_{index:04d}_{step_index:03d}'
            result = step['result']
            result = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            messages.append(Message(role='assistant', content=[
                ToolUseBlock(id=call_id, name=step['name'], input=step['arguments']),
            ]))
            messages.append(NativeToolResult(role='tool', tool_call_id=call_id, content=[
                ToolResultBlock(tool_use_id=call_id, content=result),
            ]))
        messages.extend(Message(role='assistant', content=[TextBlock(text=reply)])
                        for reply in self._environment.outbox)
        usage = self._usage()
        result = ActResult(messages=messages, input_tokens=max(0, usage['input'] - usage['cached']),
                           output_tokens=usage['output'], cache_read_tokens=usage['cached'])
        self._act_results.append(result)
        return result

    def get_trajectory(self):
        messages = [message for result in self._act_results for message in result.messages]
        tool_calls = sum(isinstance(message, NativeToolResult) for message in messages)
        llm_calls = sum(row['kind'] == 'model.response' for row in self._core.audit.records) if self._core else 0
        return NativeTrajectory(messages=messages, metrics=TrajectoryMetrics(
            total_input_tokens=sum(r.input_tokens for r in self._act_results),
            total_output_tokens=sum(r.output_tokens for r in self._act_results),
            total_cache_read_tokens=sum(r.cache_read_tokens for r in self._act_results),
            total_llm_calls=llm_calls, total_tool_calls=tool_calls,
        ))

    def collect_logs(self, dest_dir):
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        save_json(dest_dir / 'core_deliveries.json', self._deliveries)
        if self._core is not None:
            self._core.checkpoint()
        if self._core_dir.exists():
            shutil.copytree(self._core_dir, dest_dir / 'core', dirs_exist_ok=True)

    def teardown(self):
        try:
            if self._core is not None:
                self._core.close()
        finally:
            if self._mcp is not None:
                self._mcp.close()
