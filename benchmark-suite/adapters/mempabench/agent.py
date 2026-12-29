"""Use the shared core as policy inside native IX execution services."""
import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from memory.adapter import PromptHistoryEvictionPolicy
from memory.conditions.no_memory import NoMemoryAdapter
from memory.results import WriteReceipt, WriteStatus
from pa.agent.loop import AgentLoop
from pa.bus.queue import MessageBus
from pa.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from prospective_control.runtime.core import CoreAgent
from prospective_control.runtime.execution import ExecutionChannel
from prospective_control.runtime.native_turns import NativeTurns

CONDITION = 'prospective_control_file'


class CoreMemoryAdapter(NoMemoryAdapter):
    """Native transaction receipts; persistent memory belongs to CoreAgent."""
    backend_name = CONDITION
    prompt_history_eviction_policy = PromptHistoryEvictionPolicy.after_adapter_commit

    def __init__(self, **kwargs):
        super().__init__()
        self.core = None

    async def record_event(self, event):
        if self.core:
            self.core.audit.append('native_memory_adapter', 'native.memory_event', {
                'event': event.model_dump(mode='json') if hasattr(event, 'model_dump') else str(event),
                'read_only': self._mode.read_only})
            self.core.checkpoint()
        return WriteReceipt(status=WriteStatus.skipped_read_only if self._mode.read_only else WriteStatus.committed,
                            trace=self._trace(event, 'shared_core_memory_commit'))

    async def set_mode(self, mode):
        receipt = await super().set_mode(mode)
        if self.core:
            self.core.read_only_memory = mode.read_only
            self.core.checkpoint()
        return receipt

    async def reset_scope(self, scope):
        raise PermissionError('Reset requires a new independently recorded core workspace')


class Environment:
    def __init__(self):
        self.channel, self.tools = ExecutionChannel(), []
        self.clock = 1704067200.
    def now(self): return self.clock
    def catalog(self, actor):
        return [{'name': t['function']['name'], 'app': 'NativeIX',
            'description': t['function']['description'] + '\nParameters: ' + json.dumps(t['function']['parameters']),
            'arguments': {'type': 'object', 'properties': {'arguments_json': {'type': 'string'}},
                          'required': ['arguments_json'], 'additionalProperties': False},
            'write': True, 'requires_permission': False, 'confirmation_policy': 'none',
            'native_roles': ['app'], 'permission_target': '*'} for t in self.tools]
    def execute(self, name, arguments, actor):
        return self.channel.call('tool', name=name, arguments=json.loads(arguments['arguments_json']))
    def send_message(self, text): return self.channel.call('message', text=text)


class CoreProvider(LLMProvider):
    def __init__(self, workspace, adapter, key_file, model, max_calls):
        super().__init__()
        self.adapter = adapter
        self.environment = Environment()
        directory = Path(workspace) / 'prospective_core'
        context = {'memory_condition': CONDITION, 'memory_read_only': adapter._mode.read_only,
            'protocol': 'The native IX runner owns selection validation, holds, scoped consent, release, '
            'tool execution and rendering. Follow its public tool and response protocol. '
            'Use your own persistent Markdown memory. Respect read-only memory during probes.'}
        constructor = CoreAgent.resume if (directory / 'checkpoint.json').exists() else CoreAgent
        if constructor == CoreAgent.resume:
            self.core = constructor(directory, self.environment, key_file, model=model,
                public_context=context, max_calls=max_calls, read_only_memory=adapter._mode.read_only)
        else:
            self.core = constructor(directory, self.environment, key_file, model,
                public_context=context, max_calls=max_calls, context_budget_tokens=64000)
            self.core.read_only_memory = adapter._mode.read_only
        self.core.begin_session(history_cutoff=True)
        adapter.core = self.core
        self.turns = NativeTurns(self.core, self.environment.channel)
        self.seen_receipts, self.seen_feedback = set(), set()
        self.first = True
        self.model = model
        self.last_action, self.executed = None, []

    def get_default_model(self): return self.model

    async def chat(self, messages, tools=None, **kwargs):
        self.core.audit.append('native_ix_runner', 'native.provider_input', {
            'messages': messages, 'tools': tools, 'generation': kwargs})
        self.environment.tools = tools or []
        for message in reversed(messages):
            match = re.search(r'Current Time: (\d{4}-\d{2}-\d{2} \d{2}:\d{2})', str(message.get('content', '')))
            if message.get('role') == 'user' and match:
                self.environment.clock = datetime.strptime(match[1], '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc).timestamp()
                break
        self.core.world.registry = {c['name']: c for c in self.environment.catalog('agent')}
        self.core.public_context['native_system'] = [m.get('content') for m in messages if m.get('role') == 'system']
        start = max((i for i, m in enumerate(messages) if m.get('role') == 'user'
                     and '[Runtime Context' in str(m.get('content', ''))), default=1)
        self.core.public_context['native_current_turn'] = messages[start:]
        self.core.public_context['native_tool_choice'] = kwargs.get('tool_choice')
        if self.first and not self.core.read_only_memory:
            # Mainline history contains delivered dialogue, including forced-event transcripts.
            history = [{k: v for k, v in m.items() if k in {'role', 'content', 'tool_calls', 'tool_call_id', 'name'}}
                       for m in messages if m.get('role') != 'system']
            self.core.observe(json.dumps(history, ensure_ascii=False), role='observation', source='mempabench.native_public_history')
        self.first = False
        if self.turns.pending:
            receipt = next((m for m in reversed(messages) if m.get('role') == 'tool'
                            and m.get('tool_call_id') == self.turns.pending), None)
            if receipt is None:
                if self.executed:
                    raise RuntimeError('An executed native tool is missing its receipt; reconciliation required')
                # The native IX preflight can defer a business call and request selection first.
                # The registry execution recorder proves the call produced no external effect.
                self.turns.receive_tool(self.turns.pending, {'status': 'not_executed_by_native_runner',
                    'native_followup': messages[-1], 'execution_events': []})
            else:
                self.turns.receive_tool(self.turns.pending, receipt.get('content'))
            self.executed = []
            if messages[-1].get('role') == 'user':
                self.core.observe(messages[-1].get('content', ''), role='observation',
                    source='mempabench.native_protocol_feedback')
        elif messages:
            last = messages[-1]
            if last.get('role') == 'user':
                # A new native turn can repeat a previously delivered instruction verbatim.
                self.turns.receive_user(last.get('content', ''), 'mempabench.native_public_input')
            else:
                fingerprint = json.dumps(last, sort_keys=True, default=str)
                if fingerprint not in self.seen_feedback:
                    self.seen_feedback.add(fingerprint)
                    self.core.observe(last.get('content', ''), role='observation', source='mempabench.native_protocol_feedback')
        action = await asyncio.to_thread(self.turns.next)
        if action['kind'] == 'tool':
            self.last_action = action
            self.core.audit.append('adapter', 'native.provider_tool_request', action)
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                id=action['id'], name=action['name'], arguments=action['arguments'])])
        return LLMResponse(content=action['text'])

    def close(self):
        try:
            if not self.core.owner.closed:
                self.turns.close()
        finally:
            if self.adapter.core is self.core:
                self.adapter.core = None


def factory(key_file, model, max_calls):
    owners = {}

    def build(**kwargs):
        adapter = kwargs.get('memory_adapter')
        if not isinstance(adapter, CoreMemoryAdapter):
            raise TypeError('MemPABench core run requires its own memory backend in every branch')
        workspace = Path(kwargs['workspace']).resolve()
        previous = owners.get(workspace)
        if previous is not None:
            if previous.turns.worker is not None or previous.turns.pending is not None:
                raise RuntimeError('Native workspace replacement requested during an active turn')
            previous.close()
        provider = CoreProvider(workspace, adapter, key_file, model, max_calls)
        owners[workspace] = provider
        loop = AgentLoop(bus=MessageBus(), pa_llm_provider=provider,
            workspace=kwargs['workspace'], pa_model=model, restrict_to_workspace=True,
            mcp_servers=kwargs.get('mcp_servers') or {}, memory_adapter=adapter,
            memory_io_recorder=kwargs.get('memory_io_recorder'),
            require_committed_adapter_writes=kwargs.get('require_committed_adapter_writes', False),
            skip_consolidation=True)
        execute = loop.tools.execute
        async def recorded_execute(name, params):
            event = provider.core.audit.append('native_tool_registry', 'native.execution_started', {
                'name': name, 'arguments': params, 'request_id': (provider.last_action or {}).get('id')})
            provider.executed.append(event)
            result = await execute(name, params)
            provider.core.audit.append('native_tool_registry', 'native.execution_completed', {
                'name': name, 'result': result}, (event,))
            return result
        loop.tools.execute = recorded_execute
        close = loop.close_mcp
        async def close_all():
            try: await close()
            finally: provider.close()
        loop.close_mcp = close_all
        return loop
    return build
