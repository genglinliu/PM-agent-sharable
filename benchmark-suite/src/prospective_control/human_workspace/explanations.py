"""User-safe projections of actual action provenance, never full private traces."""
import json


def explain(session, identity):
    audit = session.audit
    target = audit.index.get(identity)
    if target is None or target['actor'] != 'agent' or not (
            target['kind'] == 'dialogue' and 'user' in target['visible_to'] or
            target['kind'] == 'tool.result' and not target['data'].get('tool', '').startswith('Memory.')):
        raise ValueError('Choose a delivered assistant message or application activity')
    queue, visited, records = [(identity, 0)], set(), []
    while queue and len(records) < 100:
        ref, depth = queue.pop(0)
        if ref in visited or ref not in audit.index or depth > 12:
            continue
        visited.add(ref)
        row = audit.index[ref]
        records.append(row)
        queue.extend((cause, depth + 1) for cause in row['causes'])
        if row['kind'] == 'tool.call':
            queue.extend((cause, depth + 1) for cause in row['data'].get('source_ids', []))
    action_key = next((row['data'].get('action_key') for row in records if row['data'].get('action_key')), None)
    decisions = [row for row in records if row['kind'] == 'model.decision']
    decision = next((row for row in decisions if any(item['action_key'] == action_key
        for item in row['data']['decision'].get('action_basis', []))), decisions[0] if decisions else None)
    basis = None
    if decision:
        basis = next((item for item in decision['data']['decision'].get('action_basis', [])
                      if item['action_key'] == action_key), None)
    proposed = next((row['data']['proposal'] for row in records if row['kind'] == 'action.proposed'), None)
    sources = list(basis['source_ids']) if basis else proposed['source_ids'] if proposed else []
    if not sources:
        sources = [ref for row in records if row['kind'] == 'tool.call' for ref in row['data'].get('source_ids', [])]
    if not sources and decision:
        sources = decision['data']['decision'].get('message_source_ids', [])
    evidence = []
    for ref in dict.fromkeys(sources):
        row = audit.index.get(ref)
        if row is None:
            continue
        if row['kind'] == 'memory.source_read':
            row = row['data']['source']
        if row['kind'] == 'dialogue' and row['actor'] == 'user':
            evidence.append({'kind': 'user_statement', 'time': row['time'], 'text': row['data']['text'][:1600]})
        elif row['kind'] == 'tool.result' and row['actor'] == 'agent' and row['data'].get('status') == 'ok' and not row['data'].get('tool', '').startswith('Memory.'):
            text = json.dumps(row['data']['result'], ensure_ascii=False)
            evidence.append({'kind': 'obtained_observation', 'time': row['time'], 'app': row['data']['tool'].split('.')[0],
                             'text': text[:1600], 'truncated': len(text) > 1600})
        elif row['kind'].startswith('task.') and 'agent' in row.get('visible_to', []):
            evidence.append({'kind': 'scheduled_trigger', 'time': row['time'],
                'text': row['data'].get('reason') or row['data'].get('error') or 'Registered task became due or its conditions changed.'})
        # Private memory, raw model bodies, world state and future queues are excluded.
    tasks = list(dict.fromkeys(row['data'].get('key') for row in records
        if row['kind'].startswith('task.') and row['data'].get('key') in session.tasks.rows))
    if basis:
        links = {(ref['path'], ref['fragment_id']) for ref in basis['memory_refs']}
        tasks.extend(key for key, row in session.tasks.rows.items() if key not in tasks
            and links & {(ref['path'], ref['fragment_id']) for ref in row.get('memory_refs', [])})
    if proposed:
        reason = proposed['reason']
    elif basis:
        reason = basis['reason']
    else:
        reason = 'This earlier action has no separate action-basis record.'
    return {'event_id': identity, 'reason': reason, 'uncertainties': basis['uncertainties'] if basis else [],
        'evidence': evidence[:8], 'recorded_at': target['time'], 'task_keys': tasks,
        'matter_keys': [key for key, row in session.attention.rows.items() if set(tasks) & set(row['task_keys'])
            or any(ref in visited for ref in audit.index[row['event_id']]['causes'])],
        'result': {'status': target['data'].get('status', 'delivered'),
                   'tool': target['data'].get('tool')},
        'legacy_decision_summary': decision['data']['decision'].get('decision_summary') if decision and not basis else None}
