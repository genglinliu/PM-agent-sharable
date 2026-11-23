"""Pi-Bench adapter mechanics that need neither the upstream environment nor a model."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adapters.pibench import bridge as bridge_module
from adapters.pibench.bridge import PiBridge, turn_messages
from adapters.pibench.environment import PiEnvironment, is_write


class FakeRegistry:
    def get_definitions(self):
        return [{'type': 'function', 'function': {'name': name, 'description': name,
                 'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}}
                for name in ['read_file', 'write_file', 'mcp_appworld_gmail__show_outbox_threads',
                             'mcp_appworld_gmail__send_email']]


class FakeHost:
    registry = FakeRegistry()

    def execute(self, name, arguments):
        return f'{name}:{arguments["path"]}'


class FakeCore:
    """Replays one tool call and one message through the environment, like a core decision."""
    def __init__(self, environment):
        self.environment, self.observed, self.error = environment, [], None

    def observe(self, text, **details):
        self.observed.append((details['role'] if 'role' in details else 'user', text))

    def run_ready(self, **limits):
        self.environment.execute('read_file', {'path': 'notes.md'}, 'agent')
        self.environment.send_message('Done.')


class PiBenchAdapterTests(unittest.TestCase):
    def test_native_tool_names_classify_reads_and_writes(self):
        self.assertFalse(is_write('read_file'))
        self.assertFalse(is_write('mcp_appworld_todoist__show_tasks'))
        self.assertFalse(is_write('mcp_appworld_amazon__login'))
        for name in ['write_file', 'edit_file', 'exec', 'mcp_appworld_gmail__send_email',
                     'mcp_appworld_todoist__create_project', 'unknown_tool']:
            self.assertTrue(is_write(name), name)

    def test_environment_exposes_public_schemas_and_records_steps(self):
        environment = PiEnvironment(FakeHost())
        flags = {c['name']: c['write'] for c in environment.capabilities}
        self.assertEqual(flags, {'read_file': False, 'write_file': True,
            'mcp_appworld_gmail__show_outbox_threads': False, 'mcp_appworld_gmail__send_email': True})
        self.assertEqual(environment.execute('read_file', {'path': 'a.txt'}, 'agent'), 'read_file:a.txt')
        self.assertEqual(environment.steps[0]['name'], 'read_file')
        environment.begin_turn()
        self.assertEqual((environment.steps, environment.outbox), ([], []))

    def test_turn_messages_pair_each_tool_call_with_its_result(self):
        messages = turn_messages('hi', [{'name': 'read_file', 'arguments': {'path': 'a'}, 'result': 'text'}], 'ok', 'call_000')
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(messages[1]['tool_calls'][0]['id'], messages[2]['tool_call_id'])
        self.assertEqual(messages[-1]['content'], 'ok')

    def test_bridge_resets_sessions_and_writes_native_turn_files(self):
        environment = PiEnvironment(FakeHost())
        core, sent = FakeCore(environment), []
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(bridge_module, 'request_json', side_effect=lambda url, payload=None, timeout=70: sent.append((url, payload)) or {}):
            bridge = PiBridge(core, environment, 'http://127.0.0.1:1', directory, 'core/label')
            bridge.handle({'sender_id': 'researcher', 'chat_id': 'task_1', 'content': '/new'})
            bridge.handle({'sender_id': 'researcher', 'chat_id': 'task_1', 'content': 'Summarize my notes'})
            bridge.handle({'sender_id': 'researcher', 'chat_id': 'task_1', 'content': 'Thanks'})
            self.assertEqual([payload['content'] for _, payload in sent], ['New session started.', 'Done.', 'Done.'])
            files = sorted(Path(directory).rglob('turn_*.json'))
            self.assertEqual([f.name for f in files], ['turn_0001.json', 'turn_0002.json'])
            # Native layout: trace_logs/{model}/{user}/{task}/{YYYYMMDD_HHMMSS}/turn_N.json
            self.assertEqual(files[0].relative_to(directory).parts[:3], ('core_label', 'researcher', 'task_1'))
            second = json.loads(files[1].read_text())
            self.assertEqual([m['role'] for m in second['messages']],
                             ['user', 'assistant', 'tool', 'assistant'] * 2)
            self.assertEqual(second['tool_steps'][0]['result'], 'read_file:notes.md')
        self.assertEqual(core.observed[0][0], 'observation')
        self.assertEqual(sum(role == 'observation' for role, _ in core.observed), 1)


if __name__ == '__main__': unittest.main()
