"""The core's Markdown memory store driven by a single-purpose writer call.

In the full agent, memory updates are part of each decision. A MemPABench memory condition only
receives finished turns, so this store keeps the core's own audit, MemoryFiles validation and
file layout, and asks the model for the memory_updates part of a decision alone.
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from prospective_control.agent import OpenAIClient
from prospective_control.human_workspace.memory_files import MemoryFiles, UPDATE, terms
from prospective_control.personal_world.audit import Audit, save_json
from prospective_control.personal_world.contracts import S, array, obj

CONDITION = 'prospective_control_file'
SCHEMA = obj({'memory_updates': array(UPDATE), 'summary': S})
WRITER_INSTRUCTIONS = """
You maintain an assistant's long-term Markdown memory about one user. You receive the current
memory documents and the newest conversation turn, and return memory_updates only.

Markdown is the authoritative semantic memory. Each update replaces one small file and must give
that file's delivered expected_hash; null creates a new allowed file. Allowed files are user.md,
intentions.md and journal/YYYY_MM_DD.md. INDEX.md is generated; never update it.
Keep stable headings such as '## [pref-001] Title' for important facts, intentions and scoped
preferences, and preserve unrelated entries when replacing a file.
user.md records sourced personal facts and preferences, their scope and uncertainties, including
how the user wants to be assisted in which contexts, and how that changed over time.
intentions.md records the user's words, current interpretation, unknowns and unresolved work.
journal/YYYY_MM_DD.md records obtained findings, brief reasons, effects and feedback.
Do not turn a tentative inference or one local choice into a general preference. Every claim must
distinguish user statement, obtained fact, inference and unknown. When the user corrects or
changes a preference, update the existing entry and keep what it replaced and when.
Cite only event IDs listed in new_events with citable=true as source_ids. Never store
credentials. Return an empty memory_updates array when the turn adds nothing durable.
"""


class ProspectiveMemoryStore:
    def __init__(self, state_dir, *, model, key_file=None, client=None, max_event_chars=6000):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.model, self.max_event_chars = model, max_event_chars
        self.lock = threading.RLock()
        self.audit = Audit(self.state_dir / 'audit.jsonl')
        snapshot_path = self.state_dir / 'snapshot.json'
        saved = json.loads(snapshot_path.read_text()) if snapshot_path.exists() else None
        self.files = MemoryFiles(self.state_dir / 'workspace', self.audit, saved, model)
        if saved is None and not self.files.docs:
            opened = self.audit.append('runner', 'memory_store.open', {'condition': CONDITION, 'model': model})
            self.files.initialize({}, {}, opened)
            self._save()
        self.client = client
        if client is None and key_file is not None:
            self.client = OpenAIClient(model, Path(key_file), response_hook=self._response)
        self.current_request = None

    def _save(self):
        save_json(self.state_dir / 'snapshot.json', self.files.snapshot())

    def _response(self, body):
        self.audit.append('agent', 'model.response', body, (self.current_request,))

    def documents(self):
        """Current committed documents without recording a read (safe for read-only probes)."""
        return {name: self.files.text(name) for name in sorted(self.files.docs)}

    def hashes(self):
        return {name: meta['content_hash'] for name, meta in sorted(self.files.docs.items())}

    def _record_turn(self, messages):
        events = []
        for message in messages:
            role = message.get('role')
            content = message.get('content')
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            text = (text or '')[:self.max_event_chars]
            if not text.strip():
                continue
            if role == 'user':
                event = self.audit.append('user', 'dialogue', {'role': 'user', 'text': text}, visible=('agent', 'user'))
            elif role == 'assistant':
                event = self.audit.append('agent', 'dialogue', {'role': 'assistant', 'text': text}, visible=('agent', 'user'))
            elif role == 'tool':
                event = self.audit.append('agent', 'tool.result', {'tool': str(message.get('name') or 'tool'),
                    'status': 'ok', 'result': text}, visible=('agent',))
            else:
                continue
            events.append({'event_id': event, 'role': role, 'citable': role in {'user', 'tool'}, 'text': text})
        return events

    def _read_all(self):
        """Deliver every document completely; the store requires that before a replacement."""
        reads = []
        for name in sorted(self.files.docs):
            if name == 'INDEX.md':
                continue
            offset = 0
            while offset is not None:
                read = self.files.read(name, offset=offset, max_tokens=8000)
                reads.append(read)
                offset = read['snippets'][0]['next_offset']
        return reads

    def write_turn(self, messages, *, timestamp=None, attempts=3):
        """Record one finished turn and commit the model's validated memory updates."""
        if self.client is None:
            raise RuntimeError('The memory writer has no model client')
        with self.lock:
            events = self._record_turn(messages)
            if not events:
                return {'status': 'empty_turn', 'paths': [], 'event_ids': []}
            if not any(event['citable'] for event in events):
                # Memory may only cite user statements or obtained results; none arrived this turn.
                return {'status': 'no_citable_evidence', 'paths': [], 'event_ids': [e['event_id'] for e in events]}
            moment = timestamp or datetime.now(timezone.utc)
            error = None
            for attempt in range(attempts):
                reads = self._read_all()
                payload = {'date': moment.strftime('%Y_%m_%d'), 'new_events': events,
                    'memory': [{'path': r['snippets'][0]['path'], 'content_hash': r['snippets'][0]['content_hash'],
                                'text': r['snippets'][0]['text']} for r in reads],
                    'previous_attempt_error': error}
                self.current_request = self.audit.append('agent', 'model.request', {'model': self.model,
                    'instructions': WRITER_INSTRUCTIONS, 'input': payload, 'schema': SCHEMA,
                    'max_output_tokens': 8000, 'attempt': attempt})
                try:
                    output = self.client._json('memory_writer', SCHEMA, WRITER_INSTRUCTIONS, payload, 8000)
                    changes = self.files.prepare(output['memory_updates'], reads)
                except Exception as exc:
                    error = str(exc)
                    self.audit.append('agent', 'memory.rejected', {'error': error, 'attempt': attempt},
                                      (self.current_request,))
                    continue
                if not changes:
                    return {'status': 'no_change', 'paths': [], 'event_ids': [e['event_id'] for e in events]}
                committed = self.audit.append('agent', 'memory.update', {'changes': changes,
                    'summary': output['summary']}, (self.current_request,))
                self.files.publish(changes, committed)
                self._save()
                return {'status': 'committed', 'paths': [c['path'] for c in changes], 'event_ids': [committed]}
            return {'status': 'failed', 'paths': [], 'event_ids': [], 'error': error}

    def retrieve(self, query, *, max_tokens=4000):
        """User understanding and intentions in full, then journal entries ranked by query overlap."""
        wanted, entries = terms(query or ''), []
        documents = self.documents()
        for name in ['user.md', 'intentions.md']:
            if name in documents:
                entries.append({'path': name, 'fragment_id': None, 'text': documents[name], 'score': None})
        journal = []
        for name, text in documents.items():
            if not name.startswith('journal/'):
                continue
            for fragment in self.files.fragments(text) or [{'fragment_id': None, 'text': text}]:
                journal.append({'path': name, 'fragment_id': fragment['fragment_id'], 'text': fragment['text'],
                                'score': len(wanted & terms(fragment['text']))})
        # Most relevant first; newer journal files win ties.
        journal.sort(key=lambda row: (row['score'], row['path']), reverse=True)
        result, remaining = [], max_tokens
        for row in entries + [r for r in journal if r['score']]:
            if remaining <= 0:
                break
            text = self.files.tokens.clip(row['text'], remaining)
            if not text.strip():
                continue
            remaining -= self.files.tokens.count(text)
            result.append({**row, 'text': text, 'truncated': len(text) < len(row['text'])})
        return result
