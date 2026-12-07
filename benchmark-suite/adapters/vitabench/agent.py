"""Preserve per-user core memory while respecting native subtask dialogue boundaries."""
import json
from datetime import datetime, timezone

from vita.agent.personalization_agent import PersonalizationAgent
from vita.data_model.message import AssistantMessage, ToolCall, UserMessage, ToolMessage, MultiToolMessage
from vita.memory.null_memory import NullMemory
from vita.memory.rewrite_memory import RewriteMemory
from prospective_control.runtime.core import CoreAgent
from prospective_control.runtime.execution import ExecutionChannel
from prospective_control.runtime.native_turns import NativeTurns
from prospective_control.runtime.schema import inline_definitions


class VitaEnvironment:
    def __init__(self):
        self.channel, self.tools = ExecutionChannel(), []
        self.clock = 1704067200.
        self.capture = False

    def now(self): return self.clock

    def catalog(self, actor):
        if self.capture:
            return []
        capabilities = []
        for tool in self.tools:
            kind = getattr(tool._func, '__tool_type__', None)
            if kind is None:
                raise ValueError('Native tool classification is missing: ' + tool.name)
            capabilities.append({'name': tool.name, 'app': 'LifeServices',
                'description': tool.openai_schema['function']['description'],
                'arguments': inline_definitions(tool.openai_schema['function']['parameters']),
                'write': str(getattr(kind, 'value', kind)) not in {'read', 'think'},
                'requires_permission': False, 'confirmation_policy': 'none',
                'native_roles': ['app'], 'permission_target': '*'})
        return capabilities

    def execute(self, name, arguments, actor):
        return self.channel.call('tool', name=name, arguments=arguments)

    def send_message(self, text):
        if self.capture:
            return {'status': 'internal_history_capture_acknowledgment'}
        return self.channel.call('message', text=text)


class CoreVitaAgent(PersonalizationAgent):
    def __init__(self, directory, key_file, model, user_profile, policy, max_calls):
        self.environment = VitaEnvironment()
        self.tools, self.domain_policy, self.time = [], policy, None
        self.user_profile, self.llm, self.llm_args = user_profile, model, {}
        self.memory, self._current_instruction = NullMemory(), None
        self.enable_think, self.language = False, 'chinese'
        self.core = CoreAgent(directory, self.environment, key_file, model, max_calls=max_calls,
                              public_context={'policy': policy, 'user_profile': user_profile})
        self.turns = NativeTurns(self.core, self.environment.channel)

    @property
    def system_prompt(self):
        return self.domain_policy.format(time=self.time or '2024-01-01 00:00:00')

    def update_tools(self, tools):
        self.tools = self.environment.tools = tools
        self.core.world.registry = {c['name']: c for c in self.environment.catalog('agent')}

    def set_current_instruction(self, instruction):
        self._current_instruction = instruction

    def process_interactions(self, interactions):
        if self.turns.worker:
            raise RuntimeError('Native subtask ended with an unresolved tool effect')
        public_history = RewriteMemory._format_interactions(interactions)
        if not public_history:
            return
        self.environment.capture = True
        try:
            self.core.public_context.update(phase='history_capture', protocol=
                'Process the supplied actual past interactions into your persistent memory before the next session. '
                'Business tools are unavailable during this capture phase. Preserve evidence, context and uncertainty.')
            self.core.observe(json.dumps(public_history, ensure_ascii=False), role='observation', source='vitabench.public_interaction_history')
            self.core.run_ready()
        finally:
            self.environment.capture = False

    def get_init_state(self, message_history=None):
        if self.turns.worker:
            raise RuntimeError('Cannot start a session while a native tool is pending')
        if self.time:
            text = self.time[:19]
            self.environment.clock = datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()
        self.core.begin_session(history_cutoff=True)
        self.core.public_context.update(policy=self.system_prompt, phase='subtask',
            protocol='Use native tools and retained memory to fulfill the current request. '
            'Follow native consent rules. The native assistant completion marker is ###STOP###; '
            'include it after the task is actually complete. The runner owns tool execution.')
        if message_history:
            public = [{'role': m.role, 'content': m.content} for m in message_history if m.content]
            self.core.observe(json.dumps(public, ensure_ascii=False), role='observation', source='vitabench.public_initial_history')
        return {'core_directory': str(self.core.directory)}

    def generate_next_message(self, message, state):
        if isinstance(message, UserMessage):
            self.turns.receive_user(message.content or '', 'vitabench.native_user')
        elif isinstance(message, (ToolMessage, MultiToolMessage)):
            replies = message.tool_messages if isinstance(message, MultiToolMessage) else [message]
            if len(replies) != 1:
                raise ValueError('Expected the one outstanding native tool receipt')
            reply = replies[0]
            try:
                result = json.loads(reply.content) if reply.content is not None else None
            except json.JSONDecodeError:
                result = reply.content
            self.turns.receive_tool(reply.id, result, reply.content if reply.error else None)
        else:
            raise ValueError('Unknown native message type')
        action = self.turns.next()
        if action['kind'] == 'tool':
            return AssistantMessage(role='assistant', tool_calls=[ToolCall(
                id=action['id'], name=action['name'], arguments=action['arguments'])]), state
        return AssistantMessage(role='assistant', content=action['text']), state

    def set_seed(self, seed):
        self.core.audit.append('runner', 'seed.configuration', {'environment_seed': seed,
            'model_seed': None, 'model_seed_support': 'unsupported_not_sent'})

    def close(self): self.turns.close()
