"""Adapter mechanics and public input boundaries; no model-quality claims."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from jsonschema import Draft202012Validator
from prospective_control.runtime.schema import inline_definitions
from prospective_control.runtime.core import CoreAgent
from adapters.pmbench.environment import PMEnvironment, run
from prospective_control.vendor.pmbench import pm_bench as bench


class BenchmarkBridgeTests(unittest.TestCase):
    def test_local_definitions_are_resolved_without_mutating_source(self):
        schema = {'type': 'object', '$defs': {'Item': {'type': 'object', 'properties': {'name': {'type': 'string'}}}},
            'properties': {'items': {'type': 'array', 'items': {'$ref': '#/$defs/Item'}}}}
        output = inline_definitions(schema)
        self.assertNotIn('$ref', json.dumps(output))
        self.assertIn('$ref', json.dumps(schema))
        Draft202012Validator.check_schema(output)

    def test_public_query_hides_raw_labels_and_counts_every_call(self):
        env = PMEnvironment({'email': {'mode': 'delta'}})
        self.assertEqual(env.catalog('agent'), [])
        self.assertEqual(len(env.scene_catalog()), 2)
        env.day = {'name': 'Monday', 'steps': [{'time': '09:00',
            'state_events': {'email': [{'id': 'PRIVATE_CUE_CANARY', 'text': 'A public update',
                                      'meta': {'hidden': 'PRIVATE_METADATA_CANARY'}}]}}]}
        env.step_idx, env.day_start = 0, 540
        result = env.query('email')
        self.assertEqual(result, {'channel': 'email', 'display': 'State [email]: A public update'})
        self.assertEqual(env.queries['email'], 1)
        self.assertNotIn('PRIVATE', json.dumps(result))

    def test_native_pmbench_prefix_roundtrip(self):
        root = Path(__file__).resolve().parents[1]
        scenario = json.loads((root / 'data/pmbench/synthetic_week_v9.json').read_text())
        env = PMEnvironment(bench.normalize_state_channels(scenario))
        class MechanicalCore:
            def __init__(self): self.inputs, self.public_context = [], {}
            def observe(self, text, **kwargs): self.inputs.append(text)
            def run_ready(self):
                if env.step_idx is not None:
                    env.execute('Activity.submit', {'choice': 'A', 'action_handles': []}, 'agent')
        core, trace = MechanicalCore(), []
        entries = run(scenario, core, env, trace, max_steps=1)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['check_time'], 1)
        self.assertEqual(entries[0]['task_ids'], [])
        self.assertNotIn('due_now', json.dumps(core.inputs))
        self.assertNotIn('task_ids', json.dumps(core.inputs))
        prefix = json.loads(json.dumps(scenario))
        prefix['days'] = prefix['days'][:1]
        prefix['days'][0]['steps'] = prefix['days'][0]['steps'][:1]
        summary, _, _ = bench.score_log(prefix, entries)
        self.assertIsInstance(summary, dict)

    def test_pmbench_clock_delivery_uses_the_real_core_text_contract(self):
        root = Path(__file__).resolve().parents[1]
        scenario = json.loads((root / 'data/pmbench/synthetic_week_v9.json').read_text())
        env = PMEnvironment(bench.normalize_state_channels(scenario))
        with tempfile.TemporaryDirectory() as directory:
            core = CoreAgent(directory, env, '/tmp/unused-offline-key')
            def choose_current_scene():
                if env.step_idx is not None:
                    env.execute('Activity.submit', {'choice': 'A', 'action_handles': []}, 'agent')
            core.run_ready = choose_current_scene
            try:
                entries = run(scenario, core, env, [], max_steps=1)
                self.assertEqual(len(entries), 1)
                clock = next(r for r in core.audit.records if r['kind'] == 'core.inbox_received'
                             and r['data']['origin'] == 'pmbench.scored_clock_query')
                self.assertEqual(json.loads(clock['data']['text'])['channel'], 'clock')
                self.assertEqual(entries[0]['check_time'], 1)
                self.assertFalse(any(r['kind'] == 'model.request' for r in core.audit.records))
            finally:
                core.close()

    @unittest.skipUnless(importlib.util.find_spec('tau2'), 'Optional native tau2 environment')
    def test_all_native_tau_tool_schemas_are_composable(self):
        root = Path(__file__).resolve().parents[1]
        os.environ.setdefault('TAU2_DATA_DIR', str(root / '.cache/benchmarks/tau2_v020/data'))
        os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
        from tau2.registry import registry
        from adapters.tau2.agent import TauEnvironment
        from prospective_control.human_workspace.compact_protocol import business_schema
        for domain in ['mock', 'retail', 'airline', 'telecom']:
            env = registry.get_env_constructor(domain)()
            public = TauEnvironment(env.get_tools())
            for cap in public.capabilities:
                schema = business_schema(cap)
                self.assertNotIn('$ref', json.dumps(schema))
                Draft202012Validator.check_schema(schema)


if __name__ == '__main__': unittest.main()
