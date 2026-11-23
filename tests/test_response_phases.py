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


if __name__ == '__main__': unittest.main()
