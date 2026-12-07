"""Scoped concrete-action confirmation; unknown effects never regain a token."""
import copy
import json
import uuid

from prospective_control.personal_world.audit import digest
from prospective_control.personal_world.contracts import obj, S


INSTRUCTIONS = """
SPECIFIC ACTION CONFIRMATION: A tool's confirmation_policy is an adapter-enforced
minimum. For 'specific' writes use Action.propose with the exact tool, arguments,
valid grant and short purpose; do not call the target directly. The user reviews
and confirms the specific action in the interface. A grant or a remembered 'yes'
does not approve new parameters. 'adapter' operations use their own specific
preview/confirm workflow. Do not propose the same pending action repeatedly.
After approval the runtime executes it and returns an actual result to the user.
If an effect is uncertain it must be reconciled, never automatically retried.
"""


class Approvals:
    def __init__(self, session, saved=None):
        self.session = session
        self.rows = copy.deepcopy(saved or {})
        self.active = None
        for row in self.rows.values():
            if row['status'] == 'executing':
                row['status'] = 'uncertain'
                session.audit.append('runner', 'action.effect_uncertain', {'proposal_id': row['id'],
                    'reason': 'Interrupted effect requires explicit reconciliation'}, (row['execution_event'],))

    def snapshot(self):
        return copy.deepcopy(self.rows)

    def public(self):
        rows = list(self.snapshot().values())
        for row in rows:
            row['valid_now'] = False
            row['invalid_reason'] = None
            if row['status'] == 'pending':
                try:
                    self.check(row)
                    row['valid_now'] = True
                except (ValueError, PermissionError) as exc:
                    row['invalid_reason'] = str(exc)
        return rows

    @staticmethod
    def tools():
        return [{'name': 'Action.propose', 'app': 'Action',
            'description': 'Propose an exact high-risk operation for specific user confirmation; this executes nothing.',
            'arguments': obj({'tool': S, 'arguments_json': S, 'grant_id': S, 'reason': S}),
            'write': False, 'requires_permission': False, 'native_roles': ['app'], 'permission_target': '*'}]

    def propose(self, tool, arguments_json, grant_id, reason, source, sources):
        session = self.session
        cap = next((row for row in session.agent_tools() if row['name'] == tool), None)
        if cap is None or cap.get('confirmation_policy') != 'specific':
            raise ValueError('Propose a declared specific-confirmation operation')
        if not reason.strip() or len(reason) > 2000 or not sources:
            raise ValueError('A concrete action needs a brief reason and actually obtained sources')
        grant = session.permissions.check(grant_id, tool, ['*'])
        arguments = json.loads(arguments_json)
        if not isinstance(arguments, dict):
            raise ValueError('Action arguments must be a JSON object')
        arguments['world_version'] = session.world.version
        from jsonschema import validate
        validate(arguments, cap['arguments'])
        parameters = {key: value for key, value in arguments.items() if key != 'world_version'}
        body = {'tool': tool, 'arguments': parameters, 'grant_id': grant_id, 'reason': reason,
            'source_ids': list(sources), 'world_version': session.world.version,
            'intent_revision': session.intent_revision,
            'created_at': session.world.now(), 'expires_at': min(session.world.now() + 300, grant['expires_at'])}
        for row in self.rows.values():
            if row['status'] == 'pending' and all(row.get(key) == body[key] for key in
                    ('tool', 'arguments', 'grant_id', 'world_version', 'intent_revision')) and row['expires_at'] > session.world.now():
                return copy.deepcopy(row)
        row = {'id': uuid.uuid4().hex, **body, 'proposal_hash': digest(body), 'status': 'pending',
               'receipt': None, 'approval_event': None}
        event = session.audit.append('agent', 'action.proposed', {'proposal': row}, (source, *sources), ('agent', 'user'))
        row['event_id'] = event
        self.rows[row['id']] = row
        return copy.deepcopy(row)

    def check(self, row):
        if row.get('intent_revision') != self.session.intent_revision:
            raise ValueError('User instruction revision changed or is missing; propose again')
        fields = ('tool', 'arguments', 'grant_id', 'reason', 'source_ids', 'world_version',
                  'intent_revision', 'created_at', 'expires_at')
        if digest({key: row[key] for key in fields}) != row['proposal_hash']:
            raise ValueError('Action parameters changed; propose again')
        if self.session.world.now() >= row['expires_at'] or row['world_version'] != self.session.world.version:
            raise ValueError('Action expired or application state changed; propose again')
        self.session.permissions.check(row['grant_id'], row['tool'], ['*'])

    def permits(self, name, arguments, grant):
        row = self.active
        if row is None or row['status'] != 'executing' or name != row['tool'] or grant != row['grant_id']:
            return False
        self.check(row)
        return {key: value for key, value in arguments.items() if key != 'world_version'} == row['arguments']

    def decide(self, identity, approved, cause):
        if not isinstance(approved, bool):
            raise ValueError('Choose a specific approval decision')
        row = self.rows.get(identity)
        if row is None:
            raise ValueError('Unknown action proposal')
        if row['status'] == 'executed':
            return row['receipt']
        if row['status'] != 'pending':
            raise ValueError('Action is not awaiting confirmation; uncertain effects must be reconciled')
        if approved:
            self.check(row)
        event = self.session.audit.append('user', 'action.confirmed', {'proposal_id': identity,
            'proposal_hash': row['proposal_hash'], 'approved': approved}, (cause, row['event_id']), ('agent', 'user'))
        row.update(status='executing' if approved else 'rejected', approval_event=event)
        if not approved:
            return {'status': 'rejected', 'proposal_id': identity}
        row['execution_event'] = self.session.audit.append('runner', 'action.execution_started', {
            'proposal_id': identity, 'proposal_hash': row['proposal_hash']}, (event,))
        self.session.checkpoint()
        self.active = row
        try:
            result_id = self.session.tool('agent', row['tool'], {**row['arguments'], 'world_version': row['world_version']},
                event, row['grant_id'], [*row['source_ids'], event])
            row['receipt'] = {'status': 'executed', 'proposal_id': identity, 'tool_result_event': result_id,
                              'result': self.session.audit.index[result_id]['data']['result']}
            row['status'] = 'executed'
            return copy.deepcopy(row['receipt'])
        except Exception as exc:
            row['status'] = 'uncertain'
            row['error'] = str(exc)
            self.session.audit.append('runner', 'action.effect_uncertain', {'proposal_id': identity, 'error': str(exc)},
                                      (row['execution_event'],))
            raise
        finally:
            self.active = None
            self.session.checkpoint()
