"""User simulator bindings: the unmodified native simulator, or a Responses JSON transport."""
import copy
import json
import uuid
from tau2.user.user_simulator import UserSimulator
from tau2.data_model.message import UserMessage, MultiToolMessage, ToolCall
from prospective_control.agent import OpenAIClient
from prospective_control.personal_world.audit import Audit
from prospective_control.personal_world.contracts import obj, S, NS, array


class NativeUser(UserSimulator):
    """Unmodified native tau2 user simulator (LiteLLM chat completions with native tool
    calling); this subclass only records each exchange for audit and usage accounting."""
    directory = None
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.audit = Audit(self.directory / f'user_{len(self.instances):03d}.jsonl')
        self.instances.append(self)

    def generate_next_message(self, message, state):
        from tau2.utils.llm_utils import to_litellm_messages
        # Rebuild the exact request on a copy; the native method below updates the real state.
        preview = copy.deepcopy(state)
        preview.messages.extend(message.tool_messages if isinstance(message, MultiToolMessage) else [message])
        request = self.audit.append('user', 'model.request', {'model': self.llm,
            'llm_args': copy.deepcopy(self.llm_args), 'transport': 'native_litellm_chat_completions',
            'messages': to_litellm_messages(preview.system_messages + preview.flip_roles()),
            'tools': [tool.openai_schema for tool in self.tools or []]})
        try:
            result, state = super().generate_next_message(message, state)
        except Exception as exc:
            self.audit.append('user', 'model.failure', {'error': str(exc)}, (request,))
            raise
        native_usage = result.usage or {}
        self.audit.append('user', 'model.response', {'requested_model': self.llm,
            'usage': {'input_tokens': native_usage.get('prompt_tokens') or 0,
                      'output_tokens': native_usage.get('completion_tokens') or 0},
            'cost_usd': result.cost, 'raw_response': result.raw_data}, (request,))
        return result, state

    def set_seed(self, seed):
        super().set_seed(seed)
        self.audit.append('runner', 'seed.configuration', {'environment_seed': seed,
            'model_seed': seed, 'model_seed_support': 'sent_by_native_simulator'})


class ResponsesUser(UserSimulator):
    """Keep native user prompts, role flipping, tools and stop semantics."""
    directory = None
    key_file = None
    instances = []
    # Launcher-configured sampling; None omits the parameter from the request.
    reasoning_effort = 'low'
    temperature = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.audit = Audit(self.directory / f'user_{len(self.instances):03d}.jsonl')
        self.client = OpenAIClient(self.llm, self.key_file, response_hook=self._response)
        self.client.reasoning_effort, self.client.temperature = self.reasoning_effort, self.temperature
        self.current_request = None
        self.instances.append(self)

    def _response(self, body):
        self.audit.append('user', 'model.response', body, (self.current_request,))

    def generate_next_message(self, message, state):
        state.messages.extend(message.tool_messages if isinstance(message, MultiToolMessage) else [message])
        messages = state.system_messages + state.flip_roles()
        schema = obj({'content': NS, 'tool_calls': array(obj({'name': S, 'arguments_json': S}))})
        prompt = '\n'.join(m.content or '' for m in state.system_messages)
        payload = {'messages': [m.model_dump(exclude_none=True) for m in messages[len(state.system_messages):]],
                   'tools': [tool.openai_schema for tool in self.tools or []]}
        self.current_request = self.audit.append('user', 'model.request', {'model': self.llm,
            'instructions': prompt, 'input': payload, 'schema': schema, 'max_output_tokens': 2400,
            'model_seed': None, 'model_seed_support': 'unsupported_not_sent',
            'transport': 'responses_json_user_v1', 'reasoning_effort': self.reasoning_effort,
            'temperature': self.temperature})
        try:
            output = self.client._json('tau2_user', schema, prompt, payload, 2400)
        except Exception as exc:
            self.audit.append('user', 'model.failure', {'error': str(exc)}, (self.current_request,))
            raise
        calls = [ToolCall(id='user_' + uuid.uuid4().hex, name=c['name'],
                 arguments=json.loads(c['arguments_json']), requestor='user') for c in output['tool_calls']]
        allowed = {tool.name for tool in self.tools or []}
        if any(c.name not in allowed for c in calls) or (not calls and not output['content']):
            raise ValueError('Invalid native user output')
        result = UserMessage(role='user', content=output['content'], tool_calls=calls or None,
                             cost=None, usage=None)
        state.messages.append(result)
        return result, state

    def set_seed(self, seed):
        self.audit.append('runner', 'seed.configuration', {'environment_seed': seed,
            'model_seed': None, 'model_seed_support': 'unsupported_not_sent'})
