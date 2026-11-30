"""Structured final output remains separate from public commentary messages."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from prospective_control.agent import OpenAIClient

# Discovery precedes the suite-wide model-call guard. Exercise the real parser
# with HTTP replaced below; no request can reach the network in these tests.
JSON_TRANSPORT = OpenAIClient._json


class ResponsePhaseTests(unittest.TestCase):
    def call(self, outputs):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / 'test-key'
            key.write_text('offline-test-key')
            recorded = []
            client = OpenAIClient('test-model', key, response_hook=recorded.append)
            response = {'status': 'completed', 'output': outputs,
                        'usage': {'input_tokens': 2, 'output_tokens': 3}}
            with patch('urllib.request.urlopen', return_value=io.StringIO(json.dumps(response))):
                value = JSON_TRANSPORT(client, 'test', {}, 'test', {})
            return value, recorded, client.usage

    def test_final_is_parsed_and_commentary_preserved_in_raw_trace(self):
        value, recorded, usage = self.call([
            {'type': 'message', 'phase': 'commentary', 'content': [{'type': 'output_text', 'text': 'I will inspect this.'}]},
            {'type': 'message', 'phase': 'final_answer', 'content': [{'type': 'output_text', 'text': '{"ok":true}'}]}])
        self.assertEqual(value, {'ok': True})
        self.assertEqual(len(recorded[0]['raw_response']['output']), 2)
        self.assertEqual(usage['calls'], 1)

    def test_unphased_legacy_response_is_supported(self):
        value, _, _ = self.call([{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"ok":true}'}]}])
        self.assertEqual(value, {'ok': True})

    def test_commentary_alone_cannot_become_structured_final(self):
        with self.assertRaisesRegex(RuntimeError, 'No output text'):
            self.call([{'type': 'message', 'phase': 'commentary',
                        'content': [{'type': 'output_text', 'text': '{"ok":true}'}]}])


class EndpointSelectionTests(unittest.TestCase):
    def test_key_type_and_override_select_the_endpoint(self):
        from prospective_control.agent import responses_endpoint
        with patch.dict('os.environ', {}, clear=False) as environment:
            environment.pop('MODEL_API_URL', None)
            self.assertEqual(responses_endpoint('offline-test-key'), 'https://api.openai.com/v1/responses')
            self.assertEqual(responses_endpoint('sk-or-v1-offline'), 'https://openrouter.ai/api/v1/responses')
            environment['MODEL_API_URL'] = 'http://127.0.0.1:9/v1/responses'
            self.assertEqual(responses_endpoint('sk-or-v1-offline'), 'http://127.0.0.1:9/v1/responses')

    def test_reasoning_is_omitted_and_temperature_sent_when_configured(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / 'test-key'
            key.write_text('offline-test-key')
            client = OpenAIClient('test-model', key)
            client.reasoning_effort, client.temperature = None, 0.0
            response = {'status': 'completed', 'output': [
                {'type': 'message', 'content': [{'type': 'output_text', 'text': '{"ok":true}'}]}]}
            with patch('urllib.request.urlopen', return_value=io.StringIO(json.dumps(response))) as opened:
                JSON_TRANSPORT(client, 'test', {}, 'test', {})
            body = json.loads(opened.call_args.args[0].data)
            self.assertNotIn('reasoning', body)
            self.assertEqual(body['temperature'], 0.0)
            self.assertNotIn('provider', body)


class OpenRouterTransportTests(unittest.TestCase):
    """Truncation is a repairable invalid decision; caller routing reaches the request body."""
    def send(self, response, routing=None):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / 'test-key'
            key.write_text('sk-or-offline-test-key')
            client = OpenAIClient('test-model', key)
            client.provider_routing = routing
            sent = []
            def fake(request, timeout=60):
                sent.append(json.loads(request.data))
                return io.StringIO(json.dumps(response))
            with patch('urllib.request.urlopen', side_effect=fake):
                try:
                    return JSON_TRANSPORT(client, 'test', {}, 'test', {}), sent
                except Exception as exc:
                    return exc, sent

    def test_incomplete_generation_raises_value_error(self):
        response = {'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'},
                    'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"a": "\\n\\n'}]}]}
        error, _ = self.send(response)
        self.assertIsInstance(error, ValueError)
        self.assertIn('max_output_tokens', str(error))

    def test_provider_routing_is_merged_and_default_is_unchanged(self):
        response = {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{}'}]}]}
        _, sent = self.send(response, {'order': ['baseten/fp8'], 'allow_fallbacks': False})
        self.assertEqual(sent[0]['provider'], {'require_parameters': True, 'order': ['baseten/fp8'], 'allow_fallbacks': False})
        _, sent = self.send(response)
        self.assertEqual(sent[0]['provider'], {'require_parameters': True})


class ToolTransportTests(unittest.TestCase):
    """The compact decision as one native tool call, mapped back to {"operation": {...}}."""
    schema = {'type': 'object', 'required': ['operation'], 'additionalProperties': False, 'properties': {'operation': {'anyOf': [
        {'type': 'object', 'required': ['kind', 'calls', 'reason'], 'additionalProperties': False,
         'properties': {'kind': {'enum': ['read']}, 'calls': {'type': 'array'}, 'reason': {'type': 'string'},
                        'sources': {'type': 'array'}}},
        {'type': 'object', 'required': ['kind', 'text'], 'additionalProperties': False,
         'properties': {'kind': {'enum': ['reply']}, 'text': {'type': 'string'}}}]}}}

    def send(self, message, finish='tool_calls'):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / 'test-key'
            key.write_text('sk-or-offline-test-key')
            client = OpenAIClient('z-ai/glm-5.2', key, response_hook=lambda record: hooked.append(record))
            client.provider_routing = {'order': ['deepinfra/fp4'], 'allow_fallbacks': False}
            sent, hooked = [], []
            response = {'id': 'gen-1', 'choices': [{'finish_reason': finish, 'message': message}],
                        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'cost': 0.01,
                                  'prompt_tokens_details': {'cached_tokens': 40}}}
            def fake(request, timeout=60):
                sent.append((request.full_url, json.loads(request.data)))
                return io.StringIO(json.dumps(response))
            with patch('urllib.request.urlopen', side_effect=fake):
                try:
                    value = client._tools('test', self.schema, 'rules', {'x': 1}, 800)
                except Exception as exc:
                    value = exc
            return value, sent, hooked, client.usage

    @staticmethod
    def call(name, arguments):
        return {'id': 'c1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}

    def test_one_tool_call_becomes_the_operation(self):
        value, sent, hooked, usage = self.send({'tool_calls': [self.call('reply', {'text': 'hi'})]})
        self.assertEqual(value, {'operation': {'kind': 'reply', 'text': 'hi'}})
        url, body = sent[0]
        self.assertTrue(url.endswith('/api/v1/chat/completions'))
        self.assertEqual([t['function']['name'] for t in body['tools']], ['read', 'reply'])
        self.assertNotIn('kind', body['tools'][0]['function']['parameters']['properties'])
        self.assertEqual(body['tool_choice'], 'required')
        self.assertEqual(body['provider'], {'require_parameters': True, 'order': ['deepinfra/fp4'], 'allow_fallbacks': False})
        self.assertEqual((hooked[0]['usage']['input_tokens'], hooked[0]['usage']['input_tokens_details']['cached_tokens']), (100, 40))
        self.assertEqual(usage['output_tokens'], 20)

    def test_several_reads_merge_other_combinations_are_rejected(self):
        value, *_ = self.send({'tool_calls': [self.call('read', {'calls': [1], 'reason': 'a', 'sources': ['s1']}),
                                              self.call('read', {'calls': [2], 'reason': 'b', 'sources': ['s1', 's2']})]})
        self.assertEqual(value['operation']['calls'], [1, 2])
        self.assertEqual(value['operation']['sources'], ['s1', 's2'])
        for message, finish in [({'tool_calls': [self.call('read', {'calls': [], 'reason': 'a'}), self.call('reply', {'text': 'x'})]}, 'tool_calls'),
                                ({'content': 'plain text'}, 'stop'),
                                ({'tool_calls': [{'id': 'c', 'type': 'function', 'function': {'name': 'reply', 'arguments': '{"text": '}}]}, 'tool_calls'),
                                ({'tool_calls': []}, 'length')]:
            value, *_ = self.send(message, finish)
            self.assertIsInstance(value, ValueError, message)


if __name__ == '__main__': unittest.main()
