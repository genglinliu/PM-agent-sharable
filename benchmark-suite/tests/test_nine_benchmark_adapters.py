"""Native transport types and experiment accounting boundaries."""
import dataclasses
from datetime import datetime, timezone
from enum import Enum
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.gaia2.serialization import public_result
from prospective_control.evaluation.runs import Run
from prospective_control.personal_world.audit import Audit


class NativeAdapterTests(unittest.TestCase):
    def test_pi_trace_preserves_native_json_receipts_and_call_identity(self):
        from adapters.pibench.trace import native_messages
        rows = [
            {'kind': 'dialogue', 'event_id': 'u1', 'data': {'role': 'user', 'text': 'Show the cart'}},
            {'kind': 'tool.call', 'event_id': 't1', 'data': {'name': 'mcp_appworld_amazon__show_cart',
                'arguments': {'arguments_json': '{"access_token":"synthetic"}', 'world_version': 2}}},
            {'kind': 'tool.result', 'event_id': 'r1', 'causes': ['t1', 'u1'],
             'data': {'result': '{"response":{"cart_items":[{"product_id":42}]}}'}},
            {'kind': 'dialogue', 'event_id': 'a1', 'data': {'role': 'assistant', 'text': 'Here is the cart'}}]
        messages = native_messages(rows)
        self.assertEqual(messages[1]['tool_calls'][0]['id'], messages[2]['tool_call_id'])
        self.assertEqual(json.loads(messages[2]['content'])['response']['cart_items'][0]['product_id'], 42)
        self.assertEqual(json.loads(messages[1]['tool_calls'][0]['function']['arguments']), {'access_token': 'synthetic'})
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant', 'tool', 'assistant'])

        malformed = '{"query": "cart"}{"extra": true}'
        rows[1]['data']['arguments']['arguments_json'] = malformed
        messages = native_messages(rows)
        self.assertEqual(messages[1]['tool_calls'][0]['function']['arguments'], malformed)
        self.assertEqual(messages[1]['tool_calls'][0]['id'], messages[2]['tool_call_id'])

    def test_nested_native_values_cross_json_boundary_without_losing_fields(self):
        class Status(Enum): active = 'active'
        @dataclasses.dataclass
        class Item:
            identity: str
            status: Status
            at: datetime
        value = {'items': [Item('public-id', Status.active, datetime(2026, 1, 1, tzinfo=timezone.utc))]}
        output = json.loads(json.dumps(public_result(value)))
        self.assertEqual(output['items'][0], {'identity': 'public-id', 'status': 'active',
                                            'at': '2026-01-01T00:00:00+00:00'})
        self.assertIsInstance(value['items'][0], Item)

    @unittest.skipUnless(importlib.util.find_spec('are'), 'Optional Gaia2 native environment')
    def test_actual_native_calendar_result_and_read_effect(self):
        from are.simulation.apps.calendar import CalendarEvent
        result = public_result({'events': [CalendarEvent(event_id='public-event', title='Meeting')]})
        self.assertEqual(json.loads(json.dumps(result))['events'][0]['event_id'], 'public-event')

    @unittest.skipUnless(importlib.util.find_spec('are'), 'Optional Gaia2 native environment')
    def test_gaia_wait_uses_the_complete_core_wake_result(self):
        from adapters.gaia2.agent import CoreAREAgent
        environment = SimpleNamespace(time_manager=SimpleNamespace(time=lambda: 100.0))
        config = SimpleNamespace(max_turns=None, get_base_agent_config=lambda:
                                 SimpleNamespace(simulated_generation_time_config=None))
        agent = CoreAREAgent(environment, config, Path('/tmp/unused-gaia'), 'unused', '/tmp/unused', 4)
        timeouts = []
        class WaitTool:
            name = 'System__wait_for_notification'
            def __call__(self, timeout):
                timeouts.append(timeout)
                agent.stop()
        message = SimpleNamespace(name='AgentUserInterface__send_message_to_user',
                                  class_instance=SimpleNamespace(wait_for_user_response=True))
        scenario = SimpleNamespace(get_tools=lambda: [message, WaitTool()], nb_turns=None,
                                   additional_system_prompt='Public protocol')
        stub = SimpleNamespace(run_ready=lambda **kw: {'next_due': 107.0},
                               stopping=threading.Event(), close=lambda: None,
                               audit=SimpleNamespace(append=lambda *a, **kw: None))
        # The stub intentionally has no partial task/monitor scheduler to consult.
        with patch('adapters.gaia2.agent.CoreAgent', return_value=stub), patch.object(agent, '_receive', return_value=[]):
            agent.run_scenario(scenario, None)
        self.assertEqual(timeouts, [7])

    def test_usage_counts_copied_capture_events_once_and_accepts_empty_native_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / 'run'
            audit = Audit(directory / 'capture/audit.jsonl')
            request = audit.append('agent', 'model.request', {'request': {}})
            audit.append('agent', 'model.response', {'usage': {'input_tokens': 12, 'output_tokens': 3}}, (request,))
            branch = directory / 'query/audit.jsonl'
            branch.parent.mkdir(parents=True)
            shutil.copy2(audit.path, branch)
            (directory / 'native_empty.jsonl').write_text('\n')
            run = Run.__new__(Run)
            run.root, run.directory, run.started, run.config = root, directory, time.monotonic(), {}
            with patch('prospective_control.evaluation.runs.seal_run'):
                run.finish()
            usage = json.loads((directory / 'usage.json').read_text())
            self.assertEqual((usage['attempts'], usage['calls'], usage['input_tokens'], usage['output_tokens']),
                             (1, 1, 12, 3))


if __name__ == '__main__': unittest.main()
