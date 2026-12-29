"""Branch restoration preserves memory and evidence while enforcing history boundaries."""
import json
import tempfile
import unittest
from pathlib import Path

from prospective_control.runtime.core import CoreAgent
from tests.test_runtime_core import Environment, model_for


class RuntimeRestoreTests(unittest.TestCase):
    def test_missing_recurrence_timezone_is_a_repairable_protocol_error(self):
        with tempfile.TemporaryDirectory() as directory:
            core = CoreAgent(Path(directory) / 'core', Environment(), '/tmp/unused')
            try:
                protocol = core.protocol_factory(core, core.payload())
                protocol.prepare()
                value = {'kind': 'time', 'task': None, 'text': 'A recurring reminder',
                         'at': None, 'repeat': 'daily', 'every_seconds': None,
                         'local_time': '11:00', 'timezone': None, 'weekdays': [], 'expires_at': None}
                with self.assertRaisesRegex(ValueError, 'timezone'):
                    protocol.task(value, [], {}, 'user_request')
                self.assertEqual(core.tasks.rows, {})
            finally: core.close()

    def test_resume_and_native_session_boundary_keep_memory_and_hide_raw_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = CoreAgent(root / 'core', Environment(), root / 'unused')
            source = core.observe('OLD_SESSION_CANARY')
            core.public_context = {'policy': 'public native protocol'}
            core.begin_session()
            self.assertNotIn('OLD_SESSION_CANARY', json.dumps(core.payload()))
            self.assertFalse(core.memory_files._source_allowed(source))
            core.observe('\u8bf7\u5e2e\u6211\u8bfb\u53d6\u8d44\u6599。')
            from prospective_control.human_workspace.language import response_language
            self.assertEqual(response_language(core.audit), 'zh')
            core.close()
            resumed = CoreAgent.resume(core.directory, Environment(), root / 'unused',
                                       public_context={'policy': 'rebound'}, read_only_memory=True)
            try:
                self.assertTrue(resumed.read_only_memory)
                self.assertNotIn('OLD_SESSION_CANARY', json.dumps(resumed.payload()))
                self.assertIn('\u8bf7\u5e2e\u6211\u8bfb\u53d6\u8d44\u6599。', json.dumps(resumed.payload(), ensure_ascii=False))
                self.assertTrue(resumed.audit.verify()['valid'])
            finally: resumed.close()

    def test_branch_memory_history_cutoff_read_only_and_parent_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = CoreAgent(root / 'parent', Environment(), root / 'unused')
            source = parent.observe('HISTORY_CANARY. I prefer brief answers.', source='public_user')
            def build(p):
                doc = next(d for d in p['documents'] if d['document'] == 'user.md')
                if not doc['complete']:
                    return {'kind': 'read', 'calls': [{'tool': 'Memory.read', 'arguments': {
                        'path': 'user.md', 'fragment_id': None, 'offset': 0, 'max_tokens': 4000}}],
                        'sources': p['pending_inputs'], 'reason': 'Read current memory'}
                return {'kind': 'commit', 'document': 'user', 'entry': None, 'title': 'Answer length',
                    'content': 'The user prefers brief answers.', 'origin': 'user_request',
                    'observed_facts': None, 'tasks': [], 'message': 'Preference recorded.',
                    'disposition': 'answered', 'sources': p['pending_inputs'], 'reason': 'Save explicit feedback'}
            parent.model = model_for(parent, build)
            parent.run_ready()
            parent.close()
            before = {str(p.relative_to(parent.directory)): p.read_bytes() for p in parent.directory.rglob('*') if p.is_file()}
            branch = CoreAgent.restore(parent.directory, root / 'probe', Environment(), root / 'unused',
                                       history_cutoff=True, read_only_memory=True)
            try:
                self.assertIn('brief answers', branch.memory_files.text('user.md'))
                self.assertNotIn('HISTORY_CANARY', json.dumps(branch.payload()))
                self.assertFalse(branch.memory_files._source_allowed(source))
                with self.assertRaises(PermissionError):
                    branch.commit_markdown({'memory_updates': [{'content': 'change'}]}, None, None)
                branch.observe('A new probe query')
                self.assertIn('A new probe query', json.dumps(branch.payload()))
                self.assertTrue(branch.audit.verify()['valid'])
            finally:
                branch.close()
            after = {str(p.relative_to(parent.directory)): p.read_bytes() for p in parent.directory.rglob('*') if p.is_file()}
            self.assertEqual(before, after)

    def test_unresolved_effect_cannot_be_cloned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = CoreAgent(root / 'source', Environment(), root / 'unused')
            core.audit.append('agent', 'tool.call', {'name': 'Source.read', 'arguments': {}}, (core.session_event,))
            core.close()
            with self.assertRaisesRegex(ValueError, 'unresolved'):
                CoreAgent.restore(core.directory, root / 'branch', Environment(), root / 'unused')
            self.assertFalse((root / 'branch').exists())
