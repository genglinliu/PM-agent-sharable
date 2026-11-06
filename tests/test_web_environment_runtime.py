"""Standalone environment initialization and recovery without model requests."""
import json
import tempfile
import unittest
from pathlib import Path

from prospective_control.human_workspace.session import HumanSession
from prospective_control.human_workspace.compact_protocol import CompactProtocol
from prospective_control.human_workspace.setup import initialize


class WebEnvironmentRuntimeTests(unittest.TestCase):
    def test_markdown_finance_permissions_language_and_reopening(self):
        repo = Path(__file__).resolve().parents[1]
        (repo / '.cache/tests').mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=repo / '.cache/tests') as temporary:
            root = Path(temporary); workspace = root / 'workspace'; workspace.mkdir()
            config = json.loads((repo / 'environments/finance/replay_portfolio.json').read_text())
            profile = {'id': 'environment-check', 'name': 'Demo', 'email': 'demo@sim.local', 'seed': 0}
            def open_session():
                return HumanSession(repo, workspace, profile, 'simulated', root / 'NO_KEY',
                    harness='prospective', memory_mode='markdown', input_origin='offline_environment_check',
                    finance_config=config, discovery_config={'enabled': False}, output_root=root / 'sessions')
            s = open_session()
            try:
                initialize(s)
                self.assertFalse(s.enabled)
                self.assertEqual(CompactProtocol(s, s.payload()).input['response_language'], 'en')
                self.assertTrue(s.world.apps['Mail'].get_state())
                s.command('permission', {'change': {'operation': 'grant', 'grant_id': None,
                    'tools': ['Bank.list_accounts', 'Brokerage.list_positions'], 'targets': ['*'], 'duration_seconds': 3600}})
                self.assertIn('Access to the selected apps is active', s.view()['dialogue'][-1]['data']['text'])
                self.assertEqual(s.payload()['turn']['pending_input_ids'], [])
                tools = {r['name'] for r in CompactProtocol(s, s.payload()).input['permitted_operations']}
                self.assertIn('Bank.list_accounts', tools)
                self.assertIn('Brokerage.list_positions', tools)
                self.assertNotIn('Bank.transfer', tools)
                s.command('chat', {'text': '现在请用中文看看账户。'})
                self.assertEqual(CompactProtocol(s, s.payload()).input['response_language'], 'zh')
                self.assertEqual(str(s.world.finance.ledger.balances('checking')['available_cash']), '4200.00')
            finally:
                s.close()
            s = open_session()
            try:
                self.assertEqual(CompactProtocol(s, s.payload()).input['response_language'], 'zh')
                self.assertTrue(s.permissions.public())
                self.assertTrue(s.audit.verify()['valid'])
                self.assertFalse(any(r['kind'] == 'model.request' for r in s.audit.index.values()))
            finally:
                s.close()
