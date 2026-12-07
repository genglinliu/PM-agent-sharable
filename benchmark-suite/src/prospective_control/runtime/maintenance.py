"""Budgeted memory-edit proposals; this component cannot publish memory edits."""
import copy

from prospective_control.personal_world.audit import digest
from prospective_control.personal_world.contracts import visible_source_ids


class Maintenance:
    def __init__(self, session): self.s = session

    def rows(self):
        return [r for r in self.s.audit.records if r['kind'] == 'memory.maintenance_proposed']

    def propose(self, path, fragment_id, expected_hash, content, source_ids, reason, payload):
        s = self.s
        if s.read_only_memory: raise PermissionError('Maintenance proposals are disabled in read-only branches')
        if path == 'INDEX.md' or not content.strip() or not reason.strip() or len(content.encode()) > 8192:
            raise ValueError('Maintenance proposal needs a bounded document fragment and reason')
        text = s.memory_files.text(path)
        if s.memory_files.docs[path]['content_hash'] != expected_hash:
            raise ValueError('Maintenance proposal is based on a stale memory version')
        fragment = next((f for f in s.memory_files.fragments(text) if f['fragment_id'] == fragment_id), None)
        if fragment is None:
            raise ValueError('Unknown memory fragment')
        reads = s.delivered_memory(payload)
        ranges = sorted((x['start'], x['end']) for r in reads for x in r.get('snippets', [])
                        if x['path'] == path and x['content_hash'] == expected_hash)
        covered = fragment['start']
        for start, end in ranges:
            if start > covered: break
            covered = max(covered, end)
        if covered < fragment['end']:
            raise ValueError('Read the complete target fragment before proposing maintenance')
        if not source_ids or not set(source_ids) <= visible_source_ids(payload):
            raise ValueError('Proposal requires actually delivered supporting sources')
        verified = s.memory_files._verified_sources(source_ids)
        if not verified: raise ValueError('Proposal cannot use inferred maintenance text as original evidence')
        proposal = {'path': path, 'fragment_id': fragment_id, 'expected_hash': expected_hash,
                    'content': content, 'source_ids': source_ids, 'reason': reason,
                    'authority': 'unverified_proposal', 'external_effects_allowed': False}
        identity = digest(proposal)
        existing = next((r for r in self.rows() if r['data']['proposal_id'] == identity), None)
        if existing: return copy.deepcopy(existing['data'])
        current = [r for r in self.rows() if r['data']['proposal']['expected_hash'] == s.memory_files.docs.get(r['data']['proposal']['path'], {}).get('content_hash')]
        if len(current) >= 8: raise ValueError('Maintenance proposal budget is exhausted')
        event = s.audit.append('agent', 'memory.maintenance_proposed', {'proposal_id': identity,
            'proposal': proposal}, tuple(source_ids), ('agent',))
        return {**s.audit.index[event]['data'], 'event_id': event}

    def read(self):
        return [{**copy.deepcopy(r['data']), 'event_id': r['event_id'],
                 'stale': self.s.memory_files.docs.get(r['data']['proposal']['path'], {}).get('content_hash') != r['data']['proposal']['expected_hash']}
                for r in self.rows()[-8:]]
