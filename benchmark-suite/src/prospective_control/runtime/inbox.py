"""Recover accepted public inputs and scheduling from the append-only ledger."""
import copy


def project(session, receipt):
    data = receipt['data']; role = data.get('role', 'user')
    existing = next((r for r in session.audit.records if receipt['event_id'] in r['causes']
                     and ((role == 'user' and r['actor'] == 'user' and r['kind'] == 'dialogue')
                          or (role == 'observation' and r['actor'] == 'environment' and r['kind'] == 'tool.result'))), None)
    if existing:
        return existing['event_id']
    links = tuple([receipt['event_id']] + ([data['reply_to']] if data.get('reply_to') else []))
    common = {'native_id': data.get('native_id'), 'origin': data['origin'],
              'reply_to': data.get('reply_to'), 'input_id': receipt['event_id']}
    if role == 'user':
        return session.audit.append('user', 'dialogue', {'role': 'user', 'text': data['text'], **common},
                                    links, ('agent', 'user'))
    return session.audit.append('environment', 'tool.result', {'tool': 'Environment.observation',
        'status': 'ok', 'result': data['text'], 'public_observation': True,
        'world_version': session.world.version, **common}, links, ('agent',))


def recover_local(audit, saved, workspace):
    """Publish committed local state only, even when transport happened later."""
    from prospective_control.human_workspace.local_commit import publish
    saved = copy.deepcopy(saved)
    saved['_legacy_recovery'] = 'audit_sequence' not in saved
    start = saved.get('audit_sequence', len(audit.records))
    applied = start
    for row in list(audit.records[start:]):
        if row['kind'] == 'memory.local_commit':
            saved.update(publish(audit, row, workspace))
            applied = row['sequence'] + 1
            saved['_recovered_local'] = True
    # Revision state in these committed snapshots already includes earlier inputs.
    saved['_recovery_sequence'] = applied
    return saved


def recover_inputs(session, saved):
    start = saved.get('_recovery_sequence', saved.get('audit_sequence', len(session.audit.records)))
    receipts = [r for r in session.audit.records if r['kind'] in {'core.inbox_received', 'core.user_input'}]
    recovered = []
    for row in receipts:
        if row['sequence'] < session.audit.history_start:
            continue
        ref = project(session, row)
        if row['sequence'] >= start:
            if row['data'].get('role', 'user') == 'user':
                session.note_user_revision(ref)
            recovered.append(ref)
    payload = session.payload()
    pending = payload['turn']['pending_input_ids']
    if saved.get('_legacy_recovery'):
        for ref in pending:
            if ref not in recovered:
                session.note_user_revision(ref)
    fresh = payload['turn']['new_observation_ids']
    if pending or fresh or recovered:
        session.agent_due = session.world.now()
        session.compact_blocked = None
    elif saved.get('_recovered_local'):
        session.agent_due = None
    if recovered:
        session.audit.append('runner', 'core.inputs_recovered', {
            'input_event_ids': recovered, 'pending_input_ids': pending,
            'meaning': 'Accepted input is scheduled; not a task completion acknowledgement'}, tuple(recovered))
