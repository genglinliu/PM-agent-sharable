"""Question lifecycle, separate from task completion and message delivery."""
import copy

from prospective_control.personal_world.contracts import visible_source_ids
from prospective_control.human_workspace.tasks import timestamp


TERMINAL = {'resolved', 'expired', 'superseded', 'cancelled'}


class Waits:
    def __init__(self, session):
        self.s = session
        self.rows = {}
        for event in session.audit.records:
            if event['kind'] == 'wait.state':
                self.rows[event['data']['wait']['message_event']] = {**event['data']['wait'],
                    'event_id': event['event_id'], 'sequence': event['sequence']}

    def change(self, row, state, cause, **updates):
        value = {k: copy.deepcopy(v) for k, v in row.items() if k not in {'event_id', 'sequence'}}
        value.update(state=state, version=value.get('version', 0) + 1, **updates)
        event = self.s.audit.append('agent', 'wait.state', {'wait': value},
            tuple(dict.fromkeys(ref for ref in (row.get('event_id'), cause) if ref)), ('agent',))
        self.rows[value['message_event']] = {**value, 'event_id': event,
                                            'sequence': self.s.audit.index[event]['sequence']}

    def sync(self):
        s = self.s
        for event in list(s.audit.records):
            if event['kind'] != 'communication.committed' or event['data']['disposition'] != 'waiting_user':
                continue
            message = event['data']['message_event']
            if message in self.rows: continue
            node = s.audit.index[message]
            decision = next((s.audit.index[r]['data']['decision'] for r in node['causes']
                             if s.audit.index[r]['kind'] == 'model.decision'), {})
            keys = {r['key'] for r in decision.get('tasks', []) + decision.get('task_results', [])}
            refs = [r for b in decision.get('action_basis', []) if b['action_key'] == 'message' for r in b['memory_refs']]
            bindings = [{'key': k, 'version': s.tasks.rows[k]['version']} for k in sorted(keys) if k in s.tasks.rows]
            proposals = []
            for ref in decision.get('message_source_ids', []):
                source = s.audit.index[ref]
                result = source['data'].get('result', {}) if source['kind'] == 'tool.result' else {}
                if isinstance(result, dict) and result.get('id') in s.approvals.rows:
                    proposals.append(result['id'])
            signature = [[r['path'], r['fragment_id']] for r in refs]
            for old in list(self.rows.values()):
                if old['state'] not in TERMINAL and ((signature and signature == old['memory_binding'])
                        or bindings and bindings == old['task_binding']):
                    self.change(old, 'superseded', event['event_id'], reason='A replacement question was committed')
            self.change({'message_event': message, 'question': node['data']['text'],
                'opened_sequence': event['sequence'], 'task_binding': bindings,
                'memory_binding': signature, 'proposal_binding': proposals, 'reply_ids': [], 'version': 0}, 'waiting_user', event['event_id'])
        for row in list(self.rows.values()):
            if row['state'] in TERMINAL: continue
            replies = [r['event_id'] for r in s.audit.records if r['actor'] == 'user'
                       and r['kind'] == 'dialogue' and r['data'].get('reply_to') == row['message_event']]
            if replies != row['reply_ids']:
                self.change(row, 'responded', replies[-1], reply_ids=replies)
                row = self.rows[row['message_event']]
            for identity in row.get('proposal_binding', []):
                proposal = s.approvals.rows.get(identity)
                state = ('cancelled' if not proposal or proposal['status'] == 'rejected' else
                         'resolved' if proposal['status'] == 'executed' else
                         'expired' if proposal['expires_at'] <= s.world.now() else
                         'superseded' if proposal['intent_revision'] != s.intent_revision else None)
                if state:
                    self.change(row, state, proposal['event_id'] if proposal else row['event_id'], reason='Specific confirmation state changed')
                    break
            if self.rows[row['message_event']]['state'] in TERMINAL: continue
            for binding in row['task_binding']:
                task = s.tasks.rows.get(binding['key'])
                state = ('cancelled' if not task or task['status'] == 'retracted' else
                         'superseded' if task['version'] != binding['version'] else
                         'expired' if task['expires_at'] and timestamp(task['expires_at']) <= s.world.now() else None)
                if state:
                    self.change(row, state, task['event_id'] if task else row['event_id'], reason='Bound responsibility changed')
                    break

    def update(self, message_event, expected_version, state, source_ids, reason, payload):
        self.sync()
        row = self.rows.get(message_event)
        if not row or row['version'] != expected_version or row['state'] in TERMINAL:
            raise ValueError('Wait changed or is already closed')
        if state not in TERMINAL or not reason.strip() or not source_ids:
            raise ValueError('Wait closure needs a state, reason and actual evidence')
        if not set(source_ids) <= visible_source_ids(payload):
            raise ValueError('Wait closure cites undelivered evidence')
        for ref in source_ids:
            source = self.s.audit.index[ref]
            if not (source['actor'] == 'user' and source['kind'] == 'dialogue'
                    or source['kind'] == 'tool.result' and source['data'].get('status') == 'ok'):
                raise ValueError('Use a user correction/reply or obtained result to close a wait')
        self.change(row, state, source_ids[0], reason=reason, source_ids=source_ids)
        return copy.deepcopy(self.rows[message_event])

    def view(self, *, include_closed=False, offset=0, limit=8):
        self.sync()
        floor = self.s.continuity.report_floor
        rows = sorted((r for r in self.rows.values() if r['opened_sequence'] >= floor
                       and (include_closed or r['state'] not in TERMINAL)),
                      key=lambda r: r['opened_sequence'], reverse=True)
        selected = copy.deepcopy(rows[offset:offset + limit])
        for row in selected:
            row['status'] = 'response_received_needs_review' if row['state'] == 'responded' else row['state']
            effect = next((r for r in self.s.effects.rows.values() if r['kind'] == 'message'
                           and r['message_event'] == row['message_event']), None)
            confirmed = any(r['kind'] == 'communication.delivered' and r['data'].get('message_event') == row['message_event']
                            for r in self.s.audit.records)
            row['delivery_status'] = effect['status'] if effect else 'completed' if confirmed else 'unconfirmed'
            if row['state'] == 'waiting_user' and row['delivery_status'] != 'completed':
                row['status'] = 'waiting_delivery'
        return {'items': selected, 'total': len(rows),
                'next_offset': offset + len(selected) if offset + len(selected) < len(rows) else None}
