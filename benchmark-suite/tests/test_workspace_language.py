"""Default and control-message language checks without a model backend."""
import tempfile
import unittest
from pathlib import Path

from prospective_control.personal_world.audit import Audit
from prospective_control.human_workspace.language import response_language


class WorkspaceLanguageTests(unittest.TestCase):
    def test_default_and_substantive_chat_survive_controls_and_long_history(self):
        with tempfile.TemporaryDirectory() as directory:
            audit = Audit(Path(directory) / 'audit.jsonl')
            def message(kind, text, actor='user'):
                source = audit.append(actor, kind, {})
                audit.append(actor, 'dialogue', {'text': text}, (source,), ('agent', 'user'))
            self.assertEqual(response_language(audit), 'en')
            message('human.permission', 'I authorize these application operations.')
            self.assertEqual(response_language(audit), 'en')
            message('human.chat', '\u6211\u60f3\u770b\u770b IBM。')
            for _ in range(100):
                message('human.permission', 'I authorize these application operations.')
                message('model.decision', 'Here is a finding.', 'agent')
            message('human.chat', '👍 10000')
            self.assertEqual(response_language(audit), 'zh')
            message('human.chat', 'Review my accounts.')
            self.assertEqual(response_language(audit), 'en')
            self.assertTrue(audit.verify()['valid'])
