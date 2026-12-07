"""Durable effect/outbox state, reconstructed from the same causal audit."""
import copy
import uuid

from prospective_control.personal_world.audit import digest
from .ports import UncertainEffect


class Effects:
    def __init__(self, session):
        self.s = session
        self.rows = {}
        for row in session.audit.records:
            if row['kind'] == 'effect.state':
                self.rows[row['data']['effect']['id']] = {**copy.deepcopy(row['data']['effect']),
                    'event_id': row['event_id'], 'sequence': row['sequence']}
        for effect in list(self.rows.values()):
            if effect['status'] == 'dispatching':
                self.transition(effect, 'unknown' if effect.get('write', True) else 'failed',
                                error='Interrupted after dispatch began; no automatic replay')

    def transition(self, row, status, **values):
        value = {k: copy.deepcopy(v) for k, v in row.items() if k not in {'event_id', 'sequence'}}
        value.update(status=status, version=value.get('version', 0) + 1,
                     updated_at=self.s.world.now(), **values)
        if status == 'completed': value.setdefault('completed_at', self.s.world.now())
        causes = [ref for ref in (row.get('event_id'), value.get('cause')) if ref]
        event = self.s.audit.append('agent', 'effect.state', {'effect': value}, tuple(dict.fromkeys(causes)), ('agent',))
        result = {**value, 'event_id': event, 'sequence': self.s.audit.index[event]['sequence']}
        self.rows[value['id']] = result
        return result

    def prepare(self, kind, target, arguments, cause, **metadata):
        fingerprint = digest({'kind': kind, 'target': target, 'arguments': arguments})
        if kind == 'tool' and any(r['fingerprint'] == fingerprint and r['status'] == 'unknown'
                                  for r in self.rows.values()):
            raise UncertainEffect('An equivalent external effect is unresolved')
        row = {'id': uuid.uuid4().hex, 'kind': kind, 'target': target,
            'arguments': copy.deepcopy(arguments), 'cause': cause, 'fingerprint': fingerprint,
            'generation': self.s.owner.generation, 'intent_revision': self.s.intent_revision,
            'created_at': self.s.world.now(), 'attempts': 0, 'next_attempt': self.s.world.now(),
            'version': 0, **metadata}
        return self.transition(row, 'pending')

    def unknown(self):
        return [r for r in self.rows.values() if r['status'] == 'unknown' and r.get('write', True)]

    def next_due(self):
        return min((r['next_attempt'] for r in self.rows.values()
                    if r['kind'] == 'message' and r['status'] == 'pending'), default=None)

    def pending_task(self, key, version, occurrence):
        return next((r for r in self.rows.values() if r['kind'] == 'message'
                     and (r['status'] in {'pending', 'dispatching', 'unknown'} or r.get('receipt_hold'))
                     and r.get('delivery_task') == {'key': key, 'version': version, 'occurrence': occurrence}), None)

    def view(self):
        return [{k: copy.deepcopy(r[k]) for k in ('id', 'event_id', 'kind', 'target', 'status',
                    'attempts', 'updated_at', 'generation')}
                for r in self.rows.values() if r['status'] in {'pending', 'unknown'}
                or r['kind'] == 'message' and r['status'] == 'failed']

    def recover_results(self):
        """Materialize known receipts, never execute an interrupted tool again."""
        s = self.s
        for row in list(self.rows.values()):
            if row['kind'] != 'tool': continue
            call = row['call_event']
            if any(r['kind'] == 'tool.result' and call in r['causes'] for r in s.audit.records):
                continue
            if row['status'] == 'pending':
                row = self.transition(row, 'not_dispatched', error='Interrupted before dispatch')
            status = {'completed': 'ok', 'unknown': 'unknown', 'not_dispatched': 'not_dispatched',
                      'failed': 'failed'}.get(row['status'])
            if status:
                if status == 'ok' and row.get('write'):
                    s.world.version = max(s.world.version, row.get('world_version', 0))
                s.audit.append('agent', 'tool.result', {'tool': row['target'], 'status': status,
                    'result': row.get('result'), 'error': row.get('error'), 'effect_id': row['id'],
                    'world_version': s.world.version}, (call, row['event_id']), ('agent',))

    def reconcile(self, identity, outcome, evidence):
        """Host supplies an actual public receipt/query, never a model assertion."""
        if outcome not in {'completed', 'not_dispatched', 'failed'} or not isinstance(evidence, dict) or not evidence:
            raise ValueError('Reconciliation needs a public receipt and a defined outcome')
        row = self.rows.get(identity)
        if not row or row['status'] != 'unknown':
            raise ValueError('Only an unresolved effect can be reconciled')
        source = self.s.audit.append('environment', 'tool.result', {'tool': 'Effect.reconcile',
            'status': 'ok', 'result': {'effect_id': identity, 'outcome': outcome, 'evidence': evidence},
            'public_observation': True, 'origin': 'host_reconciliation'}, (row['event_id'],), ('agent',))
        values = {'reconciliation': source}
        if outcome == 'completed':
            values.update(result=evidence.get('result', evidence), world_version=self.s.world.version + int(row.get('write', False)))
        result = self.transition(row, outcome, **values)
        if row['kind'] == 'tool' and outcome == 'completed' and row.get('write'):
            self.s.world.version = result['world_version']
        self.s.agent_due = self.s.world.now()
        return result
