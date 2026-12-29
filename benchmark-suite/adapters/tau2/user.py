"""Responses transport for the native user simulator's public tool protocol."""
import json
import uuid
from tau2.user.user_simulator import UserSimulator
from tau2.data_model.message import UserMessage, MultiToolMessage, ToolCall
from prospective_control.agent import OpenAIClient
from prospective_control.personal_world.audit import Audit
from prospective_control.personal_world.contracts import obj, S, NS, array


class ResponsesUser(UserSimulator):
    """Keep native user prompts, role flipping, tools and stop semantics."""
    directory = None
    key_file = None
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.audit = Audit(self.directory / f'user_{len(self.instances):03d}.jsonl')
        self.client = OpenAIClient(self.llm, self.key_file, response_hook=self._response)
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
            'transport': 'responses_json_user_v1', 'reasoning_effort': 'low'})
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
