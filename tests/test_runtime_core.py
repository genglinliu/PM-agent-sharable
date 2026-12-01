"""Public I/O, provenance and scheduling across the extracted shared control."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from prospective_control.personal_world.model import Model
from prospective_control.personal_world.contracts import obj, S
from prospective_control.runtime.core import CoreAgent
from prospective_control.runtime.control import AgentControl
from prospective_control.runtime.execution import ExecutionChannel


class Environment:
    def __init__(self):
        self.time = 1704067200.
        self.calls, self.messages = [], []

    def now(self): return self.time

    def catalog(self, actor):
        return [{'name': 'Source.read', 'app': 'Source', 'description': 'Read current value',
            'arguments': obj({'query': S}), 'write': False, 'requires_permission': False,
            'native_roles': ['app'], 'permission_target': '*'}]

    def execute(self, name, arguments, actor):
        self.calls.append((name, arguments))
        return {'value': 'obtained public fact'}

    def send_message(self, text):
        self.messages.append(text)
        return {'delivered': True}


def model_for(core, build):
    class Backend:
        def __init__(self, *a, response_hook=None, **kw): self.hook = response_hook
        def _json(self, name, schema, instructions, payload, limit):
            output = {'operation': build(payload)}
            self.hook({'usage': {'input_tokens': 0, 'output_tokens': 0}, 'raw_response': output})
            return output
    return Model(core.audit, core.key_file, factory=Backend)


class RuntimeCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = Environment()
        self.core = CoreAgent(self.temp.name, self.env, '/tmp/unused-test-key',
                              public_context={'policy': 'PUBLIC_POLICY_CANARY'})
    def tearDown(self):
        self.core.close()
        self.temp.cleanup()

    def test_public_policy_and_real_read_then_reply(self):
        self.core.observe('Find the public value')
        def build(p):
            observations = [r for r in p['evidence'] if r['kind'] == 'tool.result']
            if not observations:
                return {'kind': 'read', 'calls': [{'tool': 'Source.read', 'arguments': {'query': 'value'}}],
                        'sources': p['pending_inputs'], 'reason': 'Obtain actual source'}
            return {'kind': 'reply', 'text': observations[-1]['result']['value'], 'disposition': 'answered',
                    'sources': [observations[-1]['ref']], 'reason': 'Answer from obtained result'}
        self.core.model = model_for(self.core, build)
        self.core.run_ready()
        self.assertEqual(len(self.env.calls), 1)
        self.assertEqual(self.env.messages, ['obtained public fact'])
        self.assertFalse(self.core.turns.pending)
        requests = [r for r in self.core.audit.records if r['kind'] == 'model.request']
        self.assertEqual(requests[0]['data']['input']['environment']['policy'], 'PUBLIC_POLICY_CANARY')
        self.assertEqual(requests[0]['data']['context_contract_version'], 17)
        self.assertTrue(self.core.audit.verify()['valid'])

    def test_reply_notice_near_decision_limit(self):
        self.core.observe('Find the public value')
        seen = []
        def build(p):
            seen.append(p['environment'].get('decision_budget'))
            if p['environment'].get('decision_budget'):
                return {'kind': 'reply', 'text': 'Partial answer', 'disposition': 'answered',
                        'sources': p['pending_inputs'] or [p['evidence'][-1]['ref']], 'reason': 'Budget nearly used'}
            return {'kind': 'read', 'calls': [{'tool': 'Source.read', 'arguments': {'query': 'value'}}],
                    'sources': p['pending_inputs'] or [p['evidence'][-1]['ref']], 'reason': 'Keep reading'}
        self.core.model = model_for(self.core, build)
        self.core.run_ready(max_decisions=5)
        self.assertEqual(seen[:2], [None, None])
        self.assertEqual(seen[2]['decisions_remaining'], 3)
        self.assertEqual(self.env.messages, ['Partial answer'])
        self.assertNotIn('decision_budget', self.core.public_context)

    def test_shared_control_used_by_web(self):
        # Inspect ancestry in an ARE-enabled process only; standalone core imports never require it.
        import importlib.util
        if importlib.util.find_spec('are') is None:
            self.skipTest('Web host requires its optional ARE dependency')
        from prospective_control.human_workspace.session import HumanSession
        self.assertIs(HumanSession.perform, AgentControl.perform)
        self.assertIs(HumanSession.payload, AgentControl.payload)

    def test_standalone_import_with_are_blocked(self):
        code = '''
import importlib.abc,sys,tempfile
class Block(importlib.abc.MetaPathFinder):
 def find_spec(self,name,*args):
  if name=='are' or name.startswith('are.'):raise AssertionError('ARE imported')
sys.meta_path.insert(0,Block())
from prospective_control.runtime.core import CoreAgent
class Env:
 def now(self):return 1704067200.
 def catalog(self,actor):return []
with tempfile.TemporaryDirectory() as d:
 c=CoreAgent(d,Env(),'/tmp/unused');c.observe('hello');c.payload();c.close()
'''
        env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')}
        subprocess.run([sys.executable, '-c', code], env=env, check=True, capture_output=True)

    def test_external_call_requires_matching_receipt_and_executes_once(self):
        channel = ExecutionChannel(timeout=2)
        results = []
        worker = threading.Thread(target=lambda: results.append(channel.call('tool', name='Source.read', arguments={})))
        worker.start()
        action = channel.actions.get(timeout=2)
        with self.assertRaises(ValueError): channel.accept('wrong', result={})
        channel.accept(action['id'], result={'value': 1})
        worker.join(timeout=2)
        self.assertEqual(results, [{'value': 1}])
        with self.assertRaises(ValueError): channel.accept(action['id'], result={})
        self.assertTrue(channel.actions.empty())

    def test_public_observation_is_not_a_user_instruction(self):
        event = self.core.observe('A source changed', role='observation', native_id='public-1')
        payload = self.core.payload()
        self.assertEqual(payload['turn']['new_user_message_ids'], [])
        self.assertIn(event, payload['turn']['new_observation_ids'])
        self.assertTrue(self.core.memory_files._source_allowed(event))
        from prospective_control.personal_world.contracts import validate_context
        validate_context('agent', payload, 9)
        with self.assertRaises(ValueError): validate_context('agent', payload, 8)

    def test_memory_and_due_task_deliver_without_are(self):
        from prospective_control.human_workspace.tasks import _iso
        self.core.observe('Remind me in one minute')
        def build(p):
            sources = p['pending_inputs'] or [p['evidence'][-1]['ref']]
            if p['jobs']:
                return {'kind': 'result', 'task': p['tasks'][0]['ref'], 'result': 'deliver',
                        'message': 'The reminder is due.', 'retry_at': None,
                        'sources': [p['jobs'][0]['ref']], 'reason': 'Deliver the actual due job'}
            document = next(d for d in p['documents'] if d['document'] == 'intentions.md')
            if not document['complete']:
                return {'kind': 'read', 'calls': [{'tool': 'Memory.read', 'arguments': {
                    'path': 'intentions.md', 'fragment_id': None, 'offset': 0, 'max_tokens': 4000}}],
                    'sources': sources, 'reason': 'Read current intention memory'}
            return {'kind': 'commit', 'document': 'intentions', 'entry': None, 'title': 'One minute reminder',
                'content': 'The user requested a reminder in one minute.', 'origin': 'user_request',
                'observed_facts': None, 'tasks': [{'kind': 'time', 'task': None, 'text': 'Remind the user',
                    'at': _iso(self.env.now() + 60), 'repeat': 'none', 'every_seconds': None,
                    'local_time': None, 'timezone': None, 'weekdays': [], 'expires_at': None}],
                'message': 'The reminder is scheduled.', 'disposition': 'answered',
                'sources': sources, 'reason': 'Persist the actual user request and its trigger'}
        self.core.model = model_for(self.core, build)
        self.core.run_ready()
        self.assertIn('One minute reminder', self.core.memory_files.text('intentions.md'))
        self.assertEqual(self.env.messages, ['The reminder is scheduled.'])
        self.env.time += 60
        self.core.run_ready()
        self.assertEqual(self.env.messages, ['The reminder is scheduled.', 'The reminder is due.'])
        self.assertEqual(len(self.core.tasks.receipts), 1)


class ReminderValidationTests(unittest.TestCase):
    """Malformed repeat fields are repairable rejections, never session-disabling errors."""
    def task(self, **fields):
        from types import SimpleNamespace
        from prospective_control.human_workspace.compact_protocol import CompactProtocol
        protocol = CompactProtocol.__new__(CompactProtocol)
        protocol.tasks, protocol.s = {}, SimpleNamespace(world=SimpleNamespace(now=lambda: 1704067200.))
        value = {'kind': 'time', 'task': None, 'text': 'Ask for dates', 'at': None, 'repeat': 'daily',
                 'every_seconds': None, 'local_time': None, 'timezone': None, 'weekdays': [], 'expires_at': None}
        return protocol.task({**value, **fields}, ['s1'], {'path': 'intentions.md'}, 'user_request')

    def test_missing_or_invalid_repeat_fields_raise_value_error(self):
        for fields in [{}, {'local_time': '09:00'}, {'local_time': '09:00', 'timezone': 'Not/AZone'},
                       {'repeat': 'weekly', 'timezone': 'Asia/Shanghai'},
                       {'repeat': 'interval'}, {'repeat': 'interval', 'every_seconds': 0}]:
            with self.assertRaises(ValueError, msg=fields):
                self.task(**fields)

    def test_complete_daily_reminder_is_scheduled(self):
        row = self.task(local_time='09:00', timezone='Asia/Shanghai')
        self.assertEqual((row['repeat']['local_time'], row['lifecycle']), ('09:00:00', 'continuous'))
        self.assertIsNotNone(row['due_at'])


class DictionaryArgumentTests(unittest.TestCase):
    """JSON-encoded open dictionaries tolerate trailing text but keep schema validation."""
    schema = {'type': 'object', 'properties': {'filters': {'type': 'object', 'additionalProperties': True,
              'properties': {'limit': {'type': 'integer'}}}}}

    def clean(self, text):
        from prospective_control.human_workspace.compact_protocol import cleaned_arguments
        return cleaned_arguments({'filters': {'json': text}}, self.schema)['filters']

    def test_first_complete_object_is_used(self):
        for text in ['{"sort": "price_asc", "limit": 10}', '{"sort": "price_asc", "limit": 10}}',
                     '{"sort": "price_asc", "limit": 10}}}}, {', ' {"sort": "price_asc", "limit": 10}}]<tool_call>x']:
            self.assertEqual(self.clean(text), {'sort': 'price_asc', 'limit': 10}, text)

    def test_invalid_or_mistyped_json_is_rejected(self):
        for text in ['{"limit": 10', 'not json', '[1, 2]', '{"limit": "ten"}']:
            with self.assertRaises(ValueError, msg=text):
                self.clean(text)


class UntypedArgumentTests(unittest.TestCase):
    """An empty (any-value) argument schema is strict-valid and its JSON text is decoded."""
    schema = {'type': 'object', 'properties': {'title': {}, 'parent': {'type': 'string'}}, 'required': ['parent']}

    def test_strict_schema_has_no_empty_branch(self):
        from prospective_control.human_workspace.compact_protocol import strict_arguments
        title = strict_arguments(self.schema)['properties']['title']
        self.assertNotIn({}, title['anyOf'])
        self.assertEqual(title['anyOf'][0]['properties'], {'json': {'type': 'string'}})

    def test_any_json_value_is_decoded(self):
        from prospective_control.human_workspace.compact_protocol import cleaned_arguments
        for text, value in [('[{"text": {"content": "Loans"}}]', [{'text': {'content': 'Loans'}}]),
                            ('"Loans"', 'Loans'), ('3', 3)]:
            self.assertEqual(cleaned_arguments({'parent': 'p', 'title': {'json': text}}, self.schema),
                             {'parent': 'p', 'title': value})
        self.assertEqual(cleaned_arguments({'parent': 'p', 'title': None}, self.schema), {'parent': 'p'})
        with self.assertRaises(ValueError):
            cleaned_arguments({'parent': 'p', 'title': {'json': 'not json'}}, self.schema)


if __name__ == '__main__': unittest.main()
