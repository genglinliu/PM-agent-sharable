"""Offline checks for the Bedrock Converse backend and model-ID routing."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from prospective_control.agent import OpenAIClient, is_bedrock_model, make_client
from prospective_control.bedrock import BedrockClient

SCHEMA = {'type': 'object', 'properties': {'answer': {'type': 'string'}},
          'required': ['answer'], 'additionalProperties': False}


def response(content=None, stop='end_turn'):
    if content is None:
        content = [{'text': '{"answer": "ok"}'}]
    return {'output': {'message': {'role': 'assistant', 'content': content}},
            'stopReason': stop, 'usage': {'inputTokens': 11, 'outputTokens': 7, 'totalTokens': 18},
            'metrics': {'latencyMs': 5},
            'ResponseMetadata': {'RequestId': 'r1', 'HTTPStatusCode': 200,
                                 'HTTPHeaders': {'x-amzn-requestid': 'r1', 'authorization': 'secret'}}}


class FakeRuntime:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return self.reply


def client(reply=None, hook=None):
    runtime = FakeRuntime(reply or response())
    return BedrockClient('global.anthropic.claude-sonnet-5-5', response_hook=hook, runtime=runtime), runtime


class FakeClientError(Exception):
    pass
FakeClientError.__module__ = 'botocore.exceptions'

GRAMMAR_ERROR = ('An error occurred (ValidationException) when calling the Converse operation: The model '
                 'returned the following errors: The compiled grammar is too large, which would cause '
                 'performance issues. Simplify your tool schemas or reduce the number of strict tools.')


class GrammarLimitedRuntime(FakeRuntime):
    """Rejects any request that carries an enforced textFormat schema."""
    def __init__(self, reply, error=GRAMMAR_ERROR):
        super().__init__(reply)
        self.error = error

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if 'textFormat' in kwargs.get('outputConfig', {}):
            raise FakeClientError(self.error)
        return self.reply


def tool_reply(value, prefix=()):
    return response([*prefix, {'toolUse': {'toolUseId': 't1', 'name': 'n', 'input': value}}], stop='tool_use')


class GrammarFallbackTest(unittest.TestCase):
    def make(self, reply=None, error=GRAMMAR_ERROR):
        hooks = []
        runtime = GrammarLimitedRuntime(reply or tool_reply({'answer': 'ok'}), error)
        return BedrockClient('anthropic.claude-x', response_hook=hooks.append, runtime=runtime), runtime, hooks

    def test_grammar_too_large_falls_back_to_unenforced_tool(self):
        c, runtime, hooks = self.make(tool_reply({'answer': 'ok'}, prefix=[{'reasoningContent': {}}]))
        self.assertEqual(c._json('personal_world_agent', SCHEMA, 'INSTR', {'q': 1}, 50), {'answer': 'ok'})
        self.assertEqual(len(runtime.calls), 2)
        fallback = runtime.calls[1]
        self.assertEqual(fallback['outputConfig'], {'effort': 'low'})
        self.assertEqual(fallback['system'], [{'text': 'INSTR'}])
        self.assertEqual(fallback['messages'], runtime.calls[0]['messages'])
        self.assertEqual(fallback['inferenceConfig'], {'maxTokens': 50})
        spec = fallback['toolConfig']['tools'][0]['toolSpec']
        self.assertEqual(spec['name'], 'personal_world_agent')
        self.assertIs(spec['strict'], False)
        self.assertEqual(spec['inputSchema'], {'json': SCHEMA})
        self.assertEqual(fallback['toolConfig']['toolChoice'], {'auto': {}})
        self.assertEqual(hooks[0]['structured_output'], 'unenforced_tool_schema_too_complex')
        self.assertEqual(c.usage['calls'], 1)

    def test_rejected_schema_skips_enforcement_next_time(self):
        c, runtime, _ = self.make()
        c._json('n', SCHEMA, 'I', {})
        c._json('n', SCHEMA, 'I', {})
        self.assertEqual(len(runtime.calls), 3)
        self.assertIn('toolConfig', runtime.calls[2])
        self.assertNotIn('textFormat', runtime.calls[2]['outputConfig'])

    def test_fallback_text_json_accepted_with_code_fence(self):
        c, _, _ = self.make(response([{'text': '```json\n{"answer": "ok"}\n```'}]))
        self.assertEqual(c._json('n', SCHEMA, 'I', {}), {'answer': 'ok'})

    def test_fallback_without_tool_or_json_raises_value_error(self):
        # ValueError routes to the core's existing decision-rejection repair loop.
        for content in ([{'text': '<invoke name="commit"></invoke>'}], []):
            c, _, _ = self.make(response(content))
            with self.assertRaises(ValueError):
                c._json('n', SCHEMA, 'I', {})

    def test_union_limit_also_falls_back(self):
        error = ('ValidationException: The model returned the following errors: Schemas contains too many '
                 'parameters with union types (20 parameters with type arrays or anyOf). This causes '
                 'exponential compilation cost. Reduce the number of nullable or union-typed parameters '
                 '(limit: 16 parameters with unions).')
        c, runtime, hooks = self.make(error=error)
        self.assertEqual(c._json('n', SCHEMA, 'I', {}), {'answer': 'ok'})
        self.assertEqual(len(runtime.calls), 2)
        self.assertEqual(hooks[0]['structured_output'], 'unenforced_tool_schema_too_complex')

    def test_other_validation_errors_do_not_fall_back(self):
        c, runtime, _ = self.make(error='ValidationException: The provided model identifier is invalid.')
        with self.assertRaisesRegex(RuntimeError, 'Bedrock API error'):
            c._json('n', SCHEMA, 'I', {})
        self.assertEqual(len(runtime.calls), 1)

    def test_enforced_mode_recorded(self):
        hooks = []
        c, _ = client(hook=hooks.append)
        c._json('n', SCHEMA, 'I', {})
        self.assertEqual(hooks[0]['structured_output'], 'enforced')


class BedrockClientTest(unittest.TestCase):
    def test_request_shape_and_result(self):
        hooks = []
        c, runtime = client(hook=hooks.append)
        payload = {'q': 'héllo'}
        self.assertEqual(c._json('personal_world_agent', SCHEMA, 'INSTR', payload, 321), {'answer': 'ok'})
        call = runtime.calls[0]
        self.assertEqual(call['modelId'], 'global.anthropic.claude-sonnet-5-5')
        self.assertEqual(call['system'], [{'text': 'INSTR'}])
        self.assertEqual(call['messages'], [{'role': 'user', 'content': [
            {'text': json.dumps(payload, ensure_ascii=False)}]}])
        self.assertNotIn('toolConfig', call)
        self.assertEqual(call['inferenceConfig'], {'maxTokens': 321})
        output = call['outputConfig']
        self.assertEqual(output['effort'], 'low')
        self.assertEqual(output['textFormat']['type'], 'json_schema')
        structure = output['textFormat']['structure']['jsonSchema']
        self.assertEqual(structure['name'], 'personal_world_agent')
        self.assertEqual(json.loads(structure['schema']), SCHEMA)
        self.assertEqual(c.usage, {'calls': 1, 'input_tokens': 11, 'output_tokens': 7})
        hook = hooks[0]
        self.assertEqual(hook['provider'], 'bedrock')
        self.assertEqual(hook['requested_model'], 'global.anthropic.claude-sonnet-5-5')
        self.assertEqual(hook['stop_reason'], 'end_turn')
        self.assertEqual(hook['usage'], {'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18})
        self.assertEqual(hook['reasoning_effort'], 'low')

    def test_reasoning_effort_is_sent(self):
        c, runtime = client()
        c.reasoning_effort = 'high'
        c._json('n', SCHEMA, 'I', {})
        self.assertEqual(runtime.calls[0]['outputConfig']['effort'], 'high')

    def test_non_text_blocks_ignored(self):
        c, _ = client(response([{'reasoningContent': {'reasoningText': {'text': 'hm'}}},
                                {'text': '{"answer": '}, {'text': '"ok"}'}]))
        self.assertEqual(c._json('n', SCHEMA, 'I', {}), {'answer': 'ok'})

    def test_schema_name_sanitized(self):
        c, runtime = client()
        c._json('tau2 user.v1/' + 'x' * 80, SCHEMA, 'I', {})
        name = runtime.calls[0]['outputConfig']['textFormat']['structure']['jsonSchema']['name']
        self.assertRegex(name, r'^[A-Za-z0-9_-]{1,64}$')

    def test_hook_strips_headers(self):
        hooks = []
        c, _ = client(hook=hooks.append)
        c._json('n', SCHEMA, 'I', {})
        dumped = json.dumps(hooks[0])
        self.assertNotIn('HTTPHeaders', dumped)
        self.assertNotIn('secret', dumped)
        self.assertEqual(hooks[0]['response_id'], 'r1')

    def test_max_tokens_raises(self):
        c, _ = client(response(stop='max_tokens'))
        with self.assertRaisesRegex(RuntimeError, 'max_tokens'):
            c._json('n', SCHEMA, 'I', {})

    def test_missing_text_raises_after_hook(self):
        hooks = []
        c, _ = client(response([], stop='end_turn'), hook=hooks.append)
        with self.assertRaisesRegex(RuntimeError, 'No output text'):
            c._json('n', SCHEMA, 'I', {})
        self.assertEqual(len(hooks), 1)

    def test_bedrock_ignores_key_file(self):
        c = make_client('global.anthropic.claude-sonnet-5-5', Path('/nonexistent/key.txt'),
                        runtime=FakeRuntime(response()))
        self.assertIsInstance(c, BedrockClient)

    def test_missing_boto3_error_names_install(self):
        with mock.patch.dict(sys.modules, {'boto3': None}):
            with self.assertRaisesRegex(RuntimeError, 'boto3==1.44.0'):
                BedrockClient('anthropic.claude-x')

    def fake_boto3(self, session_region):
        created = {}
        class Session:
            region_name = session_region
            def client(self, service, region_name=None, config=None):
                created.update(service=service, region=region_name, config=config)
                return FakeRuntime(response())
        config = types.SimpleNamespace(Config=lambda **kw: kw)
        modules = {'boto3': types.SimpleNamespace(Session=Session),
                   'botocore': types.SimpleNamespace(config=config), 'botocore.config': config}
        return modules, created

    def test_region_falls_back_to_aws_region(self):
        modules, created = self.fake_boto3(None)
        with mock.patch.dict(sys.modules, modules), mock.patch.dict(os.environ, {'AWS_REGION': 'us-west-9'}):
            BedrockClient('anthropic.claude-x')
        self.assertEqual(created['region'], 'us-west-9')
        self.assertEqual(created['service'], 'bedrock-runtime')
        self.assertEqual(created['config']['retries'], {'total_max_attempts': 1, 'mode': 'standard'})
        self.assertEqual(created['config']['read_timeout'], 60)

    def test_profile_region_wins_and_missing_region_raises(self):
        modules, created = self.fake_boto3('eu-north-9')
        with mock.patch.dict(sys.modules, modules), mock.patch.dict(os.environ, {'AWS_REGION': 'us-west-9'}):
            BedrockClient('anthropic.claude-x')
        self.assertEqual(created['region'], 'eu-north-9')
        modules, _ = self.fake_boto3(None)
        env = {k: v for k, v in os.environ.items() if k != 'AWS_REGION'}
        with mock.patch.dict(sys.modules, modules), mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'No AWS region'):
                BedrockClient('anthropic.claude-x')


class RoutingTest(unittest.TestCase):
    def test_bedrock_ids(self):
        for model in ['global.anthropic.claude-sonnet-5-5', 'us.anthropic.x', 'anthropic.claude-x',
                      'arn:aws:bedrock:us-east-2:1:inference-profile/x']:
            self.assertTrue(is_bedrock_model(model), model)
        self.assertFalse(is_bedrock_model('gpt-6-luna'))

    def test_openai_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'key.txt'
            key.write_text('k')
            self.assertIsInstance(make_client('gpt-6-luna', key), OpenAIClient)


if __name__ == '__main__':
    unittest.main()
