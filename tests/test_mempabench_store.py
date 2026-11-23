"""Standalone Markdown memory store: validation, persistence and read-only retrieval; no model calls."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from adapters.mempabench.store import ProspectiveMemoryStore


class ScriptedClient:
    """Returns writer outputs built from the delivered request, like a model would."""
    def __init__(self, builders):
        self.builders, self.requests = list(builders), []

    def _json(self, name, schema, instructions, payload, max_output_tokens):
        self.requests.append(payload)
        return self.builders.pop(0)(payload)


def replace_user(text):
    def build(payload):
        current = next(doc for doc in payload['memory'] if doc['path'] == 'user.md')
        source = next(event['event_id'] for event in payload['new_events'] if event['citable'])
        return {'summary': 'recorded', 'memory_updates': [{'path': 'user.md', 'expected_hash': current['content_hash'],
            'content': current['text'] + text, 'source_ids': [source]}]}
    return build


def tree_hash(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob('*')) if p.is_file()}


TURN = [{'role': 'user', 'content': 'For work email drafts, show me the draft before sending.'},
        {'role': 'assistant', 'content': 'Understood, I will show drafts first.'}]


class MemoryStoreTests(unittest.TestCase):
    def test_validated_update_is_committed_and_survives_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            client = ScriptedClient([replace_user('\n## [pref-001] Work email drafts\n\nUser statement: show the draft before sending.\n')])
            store = ProspectiveMemoryStore(directory, model='test-model', client=client)
            receipt = store.write_turn(TURN)
            self.assertEqual(receipt['status'], 'committed')
            self.assertIn('user.md', receipt['paths'])
            self.assertFalse(client.requests[0]['new_events'][1]['citable'])
            reopened = ProspectiveMemoryStore(directory, model='test-model', client=ScriptedClient([]))
            self.assertIn('show the draft before sending', reopened.documents()['user.md'])
            self.assertIn('pref-001', reopened.documents()['INDEX.md'])
            self.assertEqual(reopened.hashes(), store.hashes())

    def test_invalid_update_is_rejected_then_retried_with_the_error(self):
        def stale(payload):
            return {'summary': 'bad', 'memory_updates': [{'path': 'user.md', 'expected_hash': 'stale',
                'content': '# User understanding\n', 'source_ids': ['e-missing']}]}
        with tempfile.TemporaryDirectory() as directory:
            client = ScriptedClient([stale, replace_user('\n## [pref-002] Tone\n\nUser statement: be brief.\n')])
            store = ProspectiveMemoryStore(directory, model='test-model', client=client)
            self.assertEqual(store.write_turn(TURN)['status'], 'committed')
            self.assertIn('expected_hash', client.requests[1]['previous_attempt_error'])
            failing = ProspectiveMemoryStore(directory, model='test-model', client=ScriptedClient([stale, stale]))
            before = failing.hashes()
            self.assertEqual(failing.write_turn(TURN)['status'], 'failed')
            self.assertEqual(failing.hashes(), before)

    def test_retrieval_reads_committed_memory_without_changing_any_file(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ProspectiveMemoryStore(directory, model='test-model', client=ScriptedClient(
                [replace_user('\n## [pref-001] Work email drafts\n\nUser statement: show the draft before sending.\n')]))
            store.write_turn(TURN)
            reader = ProspectiveMemoryStore(directory, model='test-model')
            before = tree_hash(directory)
            rows = reader.retrieve('email draft', max_tokens=500)
            self.assertEqual(tree_hash(directory), before)
            self.assertEqual(rows[0]['path'], 'user.md')
            self.assertIn('show the draft before sending', rows[0]['text'])
            with self.assertRaisesRegex(RuntimeError, 'no model client'):
                reader.write_turn(TURN)

    def test_turn_without_user_or_tool_evidence_makes_no_model_call(self):
        with tempfile.TemporaryDirectory() as directory:
            client = ScriptedClient([])
            store = ProspectiveMemoryStore(directory, model='test-model', client=client)
            receipt = store.write_turn([{'role': 'assistant', 'content': 'A reminder I decided to send.'}])
            self.assertEqual(receipt['status'], 'no_citable_evidence')
            self.assertEqual(client.requests, [])


if __name__ == '__main__': unittest.main()
