"""Adapt tau2 v0.2.0 messages without executing native tools twice."""
import copy
import json
import threading
from pathlib import Path

from tau2.agent.llm_agent import LLMAgent
from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, MultiToolMessage, UserMessage
from prospective_control.runtime.core import CoreAgent
from prospective_control.runtime.execution import ExecutionChannel
from prospective_control.runtime.schema import inline_definitions


class TauEnvironment:
    def __init__(self, tools):
        self.channel = ExecutionChannel()
        self.capabilities = []
        for tool in tools:
            kind = getattr(tool._func, '__tool_type__', None)
            if kind is None:
                raise ValueError('Missing native public tool classification: ' + tool.name)
            write = str(getattr(kind, 'value', kind)) not in {'read', 'think'}
            self.capabilities.append({'name': tool.name, 'app': 'Domain',
                'description': tool.openai_schema['function']['description'],
                'arguments': inline_definitions(tool.openai_schema['function']['parameters']),
                'write': write, 'requires_permission': False, 'confirmation_policy': 'none',
                'native_roles': ['app'], 'permission_target': '*'})

    def now(self):
        # tau2 supplies a turn protocol, not a simulated advancing clock.
        return 1704067200.0

    def catalog(self, actor):
        return self.capabilities

    def execute(self, name, arguments, actor):
        return self.channel.call('tool', name=name, arguments=arguments)

    def send_message(self, text):
        return self.channel.call('message', text=text)


class TauCoreAgent(LLMAgent):
    """LLMAgent ancestry satisfies the native runner's construction branch only."""
    output_root = None
    key_file = None
    max_core_calls = 200
    instances = []

    def __init__(self, tools, domain_policy, llm=None, llm_args=None):
        self.tools, self.domain_policy = tools, domain_policy
        self.environment = TauEnvironment(tools)
        index = len(self.instances)
        directory = Path(self.output_root) / f'episode_{index:03d}'
        self.core = CoreAgent(directory, self.environment, self.key_file, model=llm or 'gpt-6-luna',
            max_calls=self.max_core_calls, public_context={'policy': domain_policy,
                'protocol': 'Respond with a user message or one public domain tool call. '
                'Follow the domain policy, including any required user consent. '
                'Tool results are obtained by the native runner. No background time progression is available.',
                'clock': 'fixed adapter reference epoch; business dates follow domain policy'})
        self.worker = None
        self.pending = None
        self.instances.append(self)

    def set_seed(self, seed):
        self.core.audit.append('runner', 'seed.configuration', {
            'environment_seed': seed, 'model_seed': None, 'model_seed_support': 'unsupported_not_sent'})

    def get_init_state(self, message_history=None):
        if message_history:
            raise ValueError('Replay from mid-episode requires a core checkpoint; fresh episodes supported')
        return {'episode_directory': str(self.core.directory)}

    def _work(self):
        try:
            self.core.run_ready(stop_after_message=True)
            self.environment.channel.actions.put({'kind': 'idle'})
        except Exception as exc:
            self.environment.channel.actions.put({'kind': 'error', 'error': str(exc)})

    def generate_next_message(self, message, state):
        channel = self.environment.channel
        if isinstance(message, (ToolMessage, MultiToolMessage)):
            replies = message.tool_messages if isinstance(message, MultiToolMessage) else [message]
            if len(replies) != 1 or self.pending != replies[0].id:
                raise ValueError('Unexpected native tool receipt IDs')
            reply = replies[0]
            try:
                result = json.loads(reply.content) if reply.content is not None else None
            except json.JSONDecodeError:
                result = reply.content
            channel.accept(reply.id, result=result, error=reply.content if reply.error else None)
            self.pending = None
        elif isinstance(message, UserMessage):
            if self.worker is not None:
                raise ValueError('New user message while an external effect remains pending')
            self.core.observe(message.content or '', native_id=message.turn_idx, source='tau2.user')
        else:
            raise ValueError('Unsupported native input message')
        if self.worker is None:
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()
        action = channel.actions.get(timeout=240)
        if action['kind'] == 'tool':
            self.pending = action['id']
            return AssistantMessage(role='assistant', tool_calls=[ToolCall(id=action['id'],
                name=action['name'], arguments=action['arguments'], requestor='assistant')]), state
        if action['kind'] == 'message':
            channel.accept(action['id'], result={'status': 'handed_to_native_runner'})
            self.worker.join(timeout=30)
            if self.worker.is_alive():
                raise RuntimeError('Core did not yield after user-facing message')
            end = channel.actions.get(timeout=5)
            self.worker = None
            if end['kind'] == 'error':
                raise RuntimeError(end['error'])
            if end['kind'] != 'idle':
                raise RuntimeError('Unexpected action after message')
            return AssistantMessage(role='assistant', content=action['text']), state
        raise RuntimeError(action.get('error', 'Core yielded without a native response'))

    def close(self):
        self.core.stopping.set()
        self.environment.channel.close()
        if self.worker:
            self.worker.join(timeout=10)
        self.core.close()
