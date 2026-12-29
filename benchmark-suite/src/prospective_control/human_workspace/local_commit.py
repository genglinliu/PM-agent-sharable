"""Durable local-only commits; application effects are never part of replay."""
import copy
import uuid
import threading
from pathlib import Path

from .memory_files import MemoryFiles, hash_text


class BufferedAudit:
    """Validate all local events on copies before making one durable commitment."""
    def __init__(self, original):
        self.index = dict(original.index)
        self.records = []
        self.clock = original.clock
        self.namespace = 'local-' + uuid.uuid4().hex
        self.lock = threading.RLock()

    def history(self, actor):
        from prospective_control.personal_world.audit import Audit
        return Audit.history(self, actor)

    def append(self, actor, kind, data, causes=(), visible=()):
        if any(ref not in self.index for ref in causes):
            raise ValueError('Local change cites an absent cause')
        identity = self.namespace + ':' + str(len(self.records))
        record = {'event_id': identity, 'actor': actor, 'kind': kind, 'data': copy.deepcopy(data),
                  'causes': list(causes), 'visible_to': list(visible), 'time': self.clock()}
        self.records.append(record)
        self.index[identity] = record
        return identity

    def sources(self, actor, refs):
        if any(ref not in self.index or actor not in self.index[ref]['visible_to'] for ref in refs):
            raise ValueError('Local change cites a source not visible to its actor')


def replace_ids(value, bindings):
    if isinstance(value, str):
        return bindings.get(value, value)
    if isinstance(value, list):
        return [replace_ids(item, bindings) for item in value]
    if isinstance(value, dict):
        return {key: replace_ids(item, bindings) for key, item in value.items()}
    return value


def publish(audit, record, workspace):
    """Idempotently publish only the already committed document/control state."""
    data, commit_id = record['data'], record['event_id']
    bindings = {row['data']['_local_record']: row['event_id'] for row in audit.index.values()
                if row['data'].get('_local_commit') == commit_id and '_local_record' in row['data']}
    bindings['@commit'] = commit_id
    for planned in data['events']:
        if planned['event_id'] in bindings:
            continue
        event = audit.append(planned['actor'], planned['kind'], {
            **replace_ids(planned['data'], bindings), '_local_commit': commit_id,
            '_local_record': planned['event_id']},
            tuple(dict.fromkeys([commit_id, *replace_ids(planned['causes'], bindings)])), planned['visible_to'])
        bindings[planned['event_id']] = event
    state = replace_ids(data['after_state'], bindings)
    # All changed documents share the durable commit as their version origin.
    files = MemoryFiles.__new__(MemoryFiles)
    files.root, files.audit = Path(workspace).resolve() / 'memory', audit
    files.docs = copy.deepcopy(state['memory_files']['documents'])
    if files.root.is_symlink():
        raise ValueError('Memory root cannot be a symbolic link')
    files.root.mkdir(parents=True, exist_ok=True)
    for change in data['changes']:
        path = files.path(change['path'])
        if path.exists() and hash_text(path.read_text()) not in {
                change['expected_hash'], hash_text(change['content'])}:
            raise ValueError('Memory has external edits; preserve and reconcile before committed recovery')
        files._write(change['path'], change['content'])
        files.docs[change['path']] = {'content_hash': hash_text(change['content']),
            'event_id': commit_id, 'source_ids': change['source_ids']}
    state['memory_files']['documents'] = files.docs
    return state


def recover(audit, checkpoint, later, workspace):
    """Recover local commits or unapplied generation; never replay app effects."""
    commits = [row for row in later if row['kind'] == 'memory.local_commit']
    if not commits and not any(row['kind'].startswith(('model.', 'resource.')) for row in later):
        return checkpoint, False
    allowed = {'memory.local_commit', 'memory.local_published', 'session.closed', 'session.error',
               'model.response', 'model.failure', 'decision.not_applied', 'memory.read',
               'memory.retrieved', 'memory.listed', 'memory.source_read', 'model.request',
               'model.decision', 'model.retry_scheduled', 'memory.local_recovered',
               'session.generation_recovered'}
    commit_ids = {row['event_id'] for row in commits}
    for row in later:
        model_resource = (row['kind'] in {'resource.reserved', 'resource.settled'}
                          and row['data'].get('reservation', {}).get('kind') == 'model')
        if row['kind'] not in allowed and not model_resource and row['data'].get('_local_commit') not in commit_ids:
            if not commits:
                return checkpoint, False
            raise ValueError('External or unrelated effects after the checkpoint need explicit reconciliation')
    state = copy.deepcopy(checkpoint)
    for record in commits:
        state.update(publish(audit, record, workspace))
    # A local commit already captured accounting through its own event.
    tail = later[later.index(commits[-1]) + 1:] if commits else later
    from .resources import recover_model_resources
    state['resources'] = recover_model_resources(audit, state.get('resources'), tail)
    audit.append('runner', 'memory.local_recovered' if commits else 'session.generation_recovered', {
        'commits': [row['event_id'] for row in commits], 'external_effects_replayed': False,
        'accounting_event_ids': [r['event_id'] for r in tail if r['kind'].startswith(('model.', 'resource.'))],
        'unapplied_decisions': [r['event_id'] for r in tail if r['kind'] == 'model.decision']},
        tuple(r['event_id'] for r in later))
    return state, True
