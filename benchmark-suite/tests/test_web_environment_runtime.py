"""Standalone environment initialization and recovery without model requests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prospective_control.human_workspace.session import HumanSession
from prospective_control.human_workspace.compact_protocol import CompactProtocol
from prospective_control.human_workspace.setup import initialize


class WebEnvironmentRuntimeTests(unittest.TestCase):
    def test_default_app_adds_finance_to_existing_workspace_and_preserves_state(self):
        repo = Path(__file__).resolve().parents[1]
        (repo / '.cache/tests').mkdir(parents=True, exist_ok=True)
        paths = json.loads((repo / 'environments/finance/workspace_defaults.json').read_text())
        defaults = {mode: json.loads((repo / path).read_text()) for mode, path in paths.items()}
        with tempfile.TemporaryDirectory(dir=repo / '.cache/tests') as temporary:
            root = Path(temporary); workspace = root / 'workspace'; workspace.mkdir()
            profile = {'id': 'default-app-check', 'name': 'Demo', 'email': 'demo@sim.local', 'seed': 0}
            def open_session(mode, **kwargs):
                return HumanSession(repo, workspace, profile, mode, root / 'NO_KEY',
                    harness='prospective', memory_mode='markdown', input_origin='offline_environment_check',
                    discovery_config={'enabled': False}, output_root=root / 'sessions', **kwargs)
            s = open_session('real')
            try:
                initialize(s)
                s.command('chat', {'text': 'Keep this conversation.'})
                mail = s.world.snapshot()['apps']['Mail']
                self.assertIsNone(s.world.finance)
            finally:
                s.close()
            # Adding the default financial apps must not reset ordinary apps or dialogue.
            with patch('urllib.request.urlopen', side_effect=AssertionError('Offline check cannot use network')):
                s = open_session('real', finance_defaults=defaults)
                try:
                    self.assertEqual(s.finance_config, defaults['real'])
                    self.assertEqual(s.world.snapshot()['apps']['Mail'], mail)
                    self.assertIn('Keep this conversation.', json.dumps(s.view()['dialogue']))
                    self.assertIn('Brokerage', s.world.apps)
                    s.world.finance.ledger.post_cashflow('checking', '17.00', 'Retained test posting')
                    ledger = s.world.finance.ledger.snapshot()
                    self.assertEqual(sum(r['kind'] == 'finance.initial_configuration' for r in s.audit.index.values()), 1)
                    self.assertFalse(s.permissions.public())
                    self.assertFalse(s.enabled)
                finally:
                    s.close()
                s = open_session('real', finance_defaults=defaults)
                try:
                    self.assertEqual(s.world.finance.ledger.snapshot(), ledger)
                    self.assertEqual(sum(r['kind'] == 'finance.initial_configuration' for r in s.audit.index.values()), 1)
                    self.assertFalse(any(r['kind'] == 'model.request' for r in s.audit.index.values()))
                    self.assertTrue(s.audit.verify()['valid'])
                finally:
                    s.close()

    def test_default_manual_time_uses_replay_and_reopening_keeps_configuration(self):
        repo = Path(__file__).resolve().parents[1]
        (repo / '.cache/tests').mkdir(parents=True, exist_ok=True)
        paths = json.loads((repo / 'environments/finance/workspace_defaults.json').read_text())
        defaults = {mode: json.loads((repo / path).read_text()) for mode, path in paths.items()}
        with tempfile.TemporaryDirectory(dir=repo / '.cache/tests') as temporary:
            root = Path(temporary); workspace = root / 'workspace'; workspace.mkdir()
            profile = {'id': 'manual-app-check', 'name': 'Demo', 'email': 'demo@sim.local', 'seed': 0}
            def open_session(mode, **kwargs):
                return HumanSession(repo, workspace, profile, mode, root / 'NO_KEY',
                    harness='prospective', memory_mode='markdown', input_origin='offline_environment_check',
                    output_root=root / 'sessions', finance_defaults=defaults, **kwargs)
            s = open_session('simulated')
            try:
                self.assertEqual(s.finance_config, defaults['simulated'])
                self.assertEqual(s.world.finance.feed.mode, 'replay')
                self.assertIn('Bank', s.world.apps)
                self.assertFalse(s.enabled)
            finally:
                s.close()
            s = open_session('real')
            try:
                self.assertEqual(s.finance_config, defaults['simulated'])
                self.assertEqual(s.world.finance.feed.mode, 'replay')
            finally:
                s.close()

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
                s.command('chat', {'text': '\u73b0\u5728\u8bf7\u7528\u4e2d\u6587\u770b\u770b\u8d26\u6237。'})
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
