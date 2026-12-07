"""Bounded request projections and paged access to obtained public history."""
import copy
import json

from prospective_control.personal_world.audit import canonical, digest


class ContextBudgetExceeded(ValueError):
    pass


class PublicHistory:
    def __init__(self, session): self.s = session

    def rows(self):
        return [r for r in self.s.audit.history('agent') if r['kind'] in {'dialogue', 'tool.result'}]

    def read(self, source_id, offset=0, max_tokens=1200):
        if isinstance(offset, bool) or offset < 0 or not 1 <= max_tokens <= 2000:
            raise ValueError('History read needs a nonnegative offset and 1..2000 tokens')
        row = next((r for r in self.rows() if r['event_id'] == source_id), None)
        if row is None: raise PermissionError('Source is outside the public history window')
        text = canonical(row['data'])
        if offset > len(text): raise ValueError('Offset exceeds source length')
        part = self.s.memory_files.tokens.clip(text[offset:], max_tokens)
        end = offset + len(part)
        return {'source_id': source_id, 'content_hash': digest(row['data']), 'text': part,
                'offset': offset, 'end': end, 'truncated': end < len(text),
                'next_offset': end if end < len(text) else None,
                'meaning': 'Obtained historical content, not a fresh external observation'}

    def search(self, query, offset=0, limit=8):
        if not isinstance(query, str) or offset < 0 or not 1 <= limit <= 12:
            raise ValueError('Invalid public history query')
        terms = query.casefold().split()
        rows = [r for r in reversed(self.rows()) if all(t in canonical(r['data']).casefold() for t in terms)]
        items = [{'source_id': r['event_id'], 'actor': r['actor'], 'kind': r['kind'],
                  'time': r['time'], 'excerpt': canonical(r['data'])[:240]} for r in rows[offset:offset + limit]]
        return {'items': items, 'total': len(rows),
                'next_offset': offset + len(items) if offset + len(items) < len(rows) else None}


def govern(protocol):
    """Offload bodies, never truncate pending user instructions or rewrite history."""
    from prospective_control.human_workspace.compact_protocol import INSTRUCTIONS
    s = protocol.s; budget = s.context_budget_tokens
    def size():
        return s.memory_files.tokens.count(canonical({'input': protocol.input,
            'instructions': INSTRUCTIONS + s.environment_instructions, 'schema': protocol.schema}))
    initial = size(); omitted = []
    protocol.input['context_window'] = {'body_offloaded_refs': omitted,
        'input_budget_tokens': budget, 'historical_sources_are_not_current': True}
    protected = set(protocol.input['pending_inputs'])
    for row in protocol.input['evidence']:
        if row['kind'] == 'tool.result' and row.get('truncated'):
            row['result'] = {'body_offloaded': True, 'source': row['ref'], 'read_with': 'inspect'}
            omitted.append(row['ref'])
    candidates = sorted((r for r in protocol.input['evidence'] if r['ref'] not in protected),
        key=lambda r: (r['kind'] != 'tool.result', r['time']))
    for row in candidates:
        if size() <= budget: break
        key = 'result' if row['kind'] == 'tool.result' else 'text'
        if key not in row: continue
        row[key] = {'body_offloaded': True, 'source': row['ref'], 'read_with': 'inspect'}
        row['truncated'] = True
        if row['ref'] not in omitted: omitted.append(row['ref'])
    protocol.input['context_window'] = {'body_offloaded_refs': omitted,
        'input_budget_tokens': budget, 'historical_sources_are_not_current': True}
    final = size()
    if final > budget:
        raise ContextBudgetExceeded('Required instructions, tool schemas and current work exceed the context budget; narrow the batch or raise its explicit budget')
    s.audit.append('agent', 'context.projected', {'input_hash': digest(protocol.input),
        'initial_tokens': initial, 'projected_tokens': final, 'input_budget_tokens': budget,
        'body_offloaded_refs': omitted, 'raw_history_modified': False}, (s.session_event,))


def visible_quote(protocol, source, quote):
    """A guessed string hidden behind an offloaded body is not obtained evidence."""
    from prospective_control.human_workspace.compact_protocol import text_values
    row = next((r for r in protocol.input['evidence'] if r['ref'] == source), None)
    if row is None or not any(quote in value for value in text_values(row)):
        raise ValueError('Quote is not in the actual bounded request; inspect the original source first')
