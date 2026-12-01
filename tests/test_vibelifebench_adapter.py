"""VibeLifeBench adapter mechanics that need neither Terrarium containers nor a model."""
import importlib.util
import json
import unittest
from types import SimpleNamespace

from adapters.vibelifebench.environment import (WORKSPACE_ROOT, EventClock, VibeLifeEnvironment, event_timestamp, host_url,
                                                is_read_only, mcp_text, resolve_path)
from prospective_control.runtime.ports import PublicWorld


class FakeFs:
    def __init__(self, files=None):
        self.files = dict(files or {})

    def read_file(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path].encode()

    def write_file(self, path, content):
        self.files[path] = content.decode()


class FakeWorkspace:
    def __init__(self, files=None):
        self.fs, self.commands = FakeFs(files), []
        self.shell = SimpleNamespace(exec=self._exec)

    def _exec(self, command):
        self.commands.append(command)
        return SimpleNamespace(exit_code=0, stdout='listing', stderr='')


def tool(name, read_only=None):
    annotations = SimpleNamespace(readOnlyHint=read_only) if read_only is not None else None
    return SimpleNamespace(name=name, description=name, annotations=annotations,
                           inputSchema={'type': 'object', 'properties': {'id': {'type': 'string'}}})


class FakeMcp:
    tools = [('flight_booking', tool('search_flights')), ('flight_booking', tool('hold_booking')),
             ('notion', tool('API-retrieve-a-page')), ('calendar', tool('create_event', read_only=False)),
             ('weather', tool('lookup_alerts', read_only=True))]

    def __init__(self):
        self.calls = []

    def execute(self, server, name, arguments):
        self.calls.append((server, name, arguments))
        return {'ok': True}


class VibeLifeAdapterTests(unittest.TestCase):
    def test_tool_classification_prefers_server_hints(self):
        self.assertTrue(is_read_only('search_flights'))
        self.assertTrue(is_read_only('API-retrieve-a-page'))
        self.assertFalse(is_read_only('hold_booking'))
        self.assertFalse(is_read_only('search_flights', SimpleNamespace(readOnlyHint=False)))
        self.assertTrue(is_read_only('pay_invoice', SimpleNamespace(readOnlyHint=True)))
        self.assertFalse(is_read_only('unknown'))

    def test_paths_stay_inside_public_workspace_roots(self):
        self.assertEqual(resolve_path('notes/a.md'), f'{WORKSPACE_ROOT}/notes/a.md')
        self.assertEqual(resolve_path('/workspace/DOCUMENTS.md'), '/workspace/DOCUMENTS.md')
        for bad in ['../../etc/passwd', '/terrarium/partial_scores/stage_0.json', '/etc/hosts', '']:
            with self.assertRaises((PermissionError, ValueError), msg=bad):
                resolve_path(bad)

    def test_docker_network_url_is_rewritten_to_host_port(self):
        url = host_url('http://terrarium-ab-calendar_mock-default:8000/mcp', lambda name, port: ('127.0.0.1', 41000))
        self.assertEqual(url, 'http://127.0.0.1:41000/mcp')

    def test_mcp_results_decode_json_and_raise_server_errors(self):
        ok = SimpleNamespace(structuredContent={'result': '{"a": 1}'}, content=[], isError=False)
        self.assertEqual(mcp_text(ok), {'a': 1})
        text = SimpleNamespace(structuredContent=None, content=[SimpleNamespace(text='plain')], isError=False)
        self.assertEqual(mcp_text(text), 'plain')
        with self.assertRaises(RuntimeError):
            mcp_text(SimpleNamespace(structuredContent=None, content=[SimpleNamespace(text='bad id')], isError=True))

    def test_catalog_uses_native_names_and_routes_calls(self):
        mcp = FakeMcp()
        environment = VibeLifeEnvironment(FakeWorkspace(), mcp, clock=lambda: 1.0)
        flags = {c['name']: c['write'] for c in environment.capabilities if not c['name'].startswith('Workspace.')}
        self.assertEqual(flags, {'flight_booking__search_flights': False, 'flight_booking__hold_booking': True,
                                 'notion__API-retrieve-a-page': False, 'calendar__create_event': True,
                                 'weather__lookup_alerts': False})
        self.assertEqual(environment.execute('flight_booking__hold_booking', {'id': 'x'}, 'agent'), {'ok': True})
        self.assertEqual(mcp.calls, [('flight_booking', 'hold_booking', {'id': 'x'})])
        self.assertEqual(environment.steps[0]['name'], 'flight_booking__hold_booking')
        self.assertEqual(PublicWorld(environment).now(), 1.0)

    def test_identical_read_in_one_delivery_is_served_once(self):
        mcp = FakeMcp()
        environment = VibeLifeEnvironment(FakeWorkspace(), mcp, clock=lambda: 1.0)
        read = lambda: environment.execute('flight_booking__search_flights', {'to': 'UIO', 'n': 2}, 'agent')
        self.assertEqual(read(), {'ok': True})
        repeated = environment.execute('flight_booking__search_flights', {'n': 2, 'to': 'UIO'}, 'agent')
        self.assertEqual(repeated['result'], {'ok': True})
        self.assertIn('repeated_read', repeated)
        self.assertEqual(len(mcp.calls), 1)
        self.assertEqual(len(environment.steps), 2)
        # A write, or a new delivery, sends the next read to the service again.
        environment.execute('flight_booking__hold_booking', {'id': 'x'}, 'agent')
        self.assertEqual(read(), {'ok': True})
        environment.begin_turn()
        self.assertEqual(read(), {'ok': True})
        self.assertEqual(len(mcp.calls), 4)

    def test_file_tools_write_read_append_and_bootstrap(self):
        workspace = FakeWorkspace({f'{WORKSPACE_ROOT}/USER.md': 'Lin Qiao', f'{WORKSPACE_ROOT}/OTHER.md': 'x'})
        environment = VibeLifeEnvironment(workspace, FakeMcp())
        environment.execute('Workspace.write_file', {'path': 'log.md', 'content': 'a'}, 'agent')
        environment.execute('Workspace.append_file', {'path': 'log.md', 'content': 'b'}, 'agent')
        read = environment.execute('Workspace.read_file', {'path': f'{WORKSPACE_ROOT}/log.md'}, 'agent')
        self.assertEqual(read['content'], 'ab')
        self.assertEqual(environment.bootstrap_files(), {'USER.md': 'Lin Qiao'})
        environment.execute('Workspace.list_dir', {'path': "it's"}, 'agent')
        self.assertIn("'\"'\"'", workspace.commands[-1])  # shell-quoted path
        environment.send_message('Done.')
        environment.begin_turn()
        self.assertEqual((environment.steps, environment.outbox), ([], []))


    def test_event_header_time_drives_a_monotonic_clock(self):
        from datetime import datetime
        stamp = datetime.fromisoformat('2026-07-24T09:10:00+08:00').timestamp()
        self.assertEqual(event_timestamp('[来自 林乔 的消息 @ 2026-07-24 09:10:00+08:00]\nhi'), stamp)
        self.assertEqual(event_timestamp('[世界事件 @ 2026-08-16 08:20:00-05:00，来源 航班订单]\nx'),
                         datetime.fromisoformat('2026-08-16T08:20:00-05:00').timestamp())
        self.assertIsNone(event_timestamp('no header\n@ 2026-07-24 09:10:00+08:00'))
        wall = [1000.0]
        clock = EventClock(wall=lambda: wall[0])
        self.assertEqual(clock(), 1000.0)  # before any event: wall time
        clock.deliver('[x @ 2026-07-24 09:10:00+08:00]')
        wall[0] += 30
        self.assertEqual(clock(), stamp + 30)  # time runs within an event
        clock.deliver('[no time here]')
        self.assertEqual(clock(), stamp + 30)
        clock.deliver('[x @ 2026-07-24 09:00:00+08:00]')  # an earlier header never moves time back
        self.assertEqual(clock(), stamp + 30)
        environment = VibeLifeEnvironment(FakeWorkspace(), FakeMcp(), clock=clock)
        self.assertEqual(environment.now(), stamp + 30)

@unittest.skipUnless(importlib.util.find_spec('terrarium'), 'Terrarium runtime not installed')
class TerrariumAgentTests(unittest.TestCase):
    def test_act_returns_tool_blocks_and_reply(self):
        from adapters.vibelifebench.agent import ProspectiveCoreAgent
        environment = VibeLifeEnvironment(FakeWorkspace(), FakeMcp())

        class FakeCore:
            error = None
            audit = SimpleNamespace(records=[{'kind': 'model.response', 'data': {'usage': {
                'input_tokens': 100, 'output_tokens': 10, 'input_tokens_details': {'cached_tokens': 60}}}}])

            def observe(self, text, **details):
                self.observed = (text, details)

            def run_ready(self, **limits):
                self.limits = limits
                environment.execute('flight_booking__search_flights', {'id': 'PVG'}, 'agent')
                environment.send_message('Searched.')

        agent = ProspectiveCoreAgent('z-ai/glm-5.2', '/dev/null', '/tmp/unused')
        agent._core, agent._environment = FakeCore(), environment
        result = agent.act('[来自 林乔 的消息 @ 2026-07-24 09:10:00+08:00]\nhi')
        self.assertEqual(result.messages[0].role, 'user')
        use = result.messages[1].content[0]
        self.assertEqual((use.type, use.name, use.input), ('tool_use', 'flight_booking__search_flights', {'id': 'PVG'}))
        self.assertEqual(result.messages[2].content[0].tool_use_id, use.id)
        self.assertEqual(result.messages[-1].content[0].text, 'Searched.')
        self.assertEqual((result.input_tokens, result.cache_read_tokens, result.output_tokens), (40, 60, 10))
        self.assertEqual(agent.get_trajectory().metrics.total_tool_calls, 1)
        # Work continues after a sent message; the benchmark calls the agent only on events.
        self.assertFalse(agent._core.limits['stop_after_message'])


if __name__ == '__main__':
    unittest.main()
