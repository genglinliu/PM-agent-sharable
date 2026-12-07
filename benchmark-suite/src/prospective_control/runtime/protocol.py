"""Compact always-on operations over canonical public core context."""
import copy
import json

from prospective_control.personal_world.contracts import obj, S, NS
from prospective_control.human_workspace.compact_protocol import CompactProtocol


class EnvironmentProtocol(CompactProtocol):
    """Versioned public policy context over the existing compact operations."""
    version = 20

    def __init__(self, session, payload):
        super().__init__(session, payload)
        from .context import govern
        govern(self)

    def prepare(self):
        value = super().prepare()
        # This compiler binds source IDs for rule updates; the model should not
        # construct opaque IDs through the generic app-write operation.
        internal_writes = {'Instructions.update', 'Waits.update', 'Maintenance.propose'}
        for name in internal_writes:
            self.capabilities.pop(name, None)
            self.grants.pop(name, None)
        value['permitted_operations'] = [r for r in value['permitted_operations'] if r['name'] not in internal_writes]
        value['local_operations'].update(instruction='Retain/revise/retract an explicit complete user rule',
                                         notify='Commit a sourced inferred information/result/decision/risk update')
        value['environment'] = copy.deepcopy(self.s.public_context)
        continuity = copy.deepcopy(self.payload['continuity'])
        for i, rule in enumerate(continuity['instructions'], 1):
            ref = 'i' + str(i)
            self.sources[ref] = rule['event_id']
            rule['ref'] = ref
        for i, report in enumerate(continuity['reported'], 1):
            ref = 'r' + str(i)
            self.sources[ref] = report['event_id']
            report['ref'] = ref
        task_refs = {r['key']: ref for ref, r in self.tasks.items()}
        for row in continuity['continuations'] + continuity['progress']:
            row['task'] = task_refs.get(row['task_key'])
        value['continuity'] = continuity
        self.wait_refs = {}
        for i, row in enumerate(continuity['user_waits'], 1):
            ref = 'w' + str(i)
            row['ref'] = ref
            self.wait_refs[ref] = row
            self.sources[ref] = row['event_id']
        from .responsibilities import projection
        self.input_pending_users = [ref for ref in value['pending_inputs']
            if self.s.audit.index[self.sources[ref]]['actor'] == 'user']
        value['responsibility_review'] = projection(self)
        value['local_operations']['capture'] = 'Persist explicit responsibility coverage and register related tasks atomically'
        return value

    def make_schema(self):
        schema = super().make_schema()
        variants = schema['properties']['operation']['anyOf']
        commit = next(v for v in variants if v['properties']['kind']['enum'] == ['commit'])
        notify = copy.deepcopy(commit)
        notify['properties']['kind'] = {'type': 'string', 'enum': ['notify']}
        notify['properties']['contact_kind'] = {'type': 'string', 'enum': ['information', 'result', 'decision', 'risk']}
        notify['properties']['change_summary'] = NS
        notify['required'] += ['contact_kind', 'change_summary']
        variants.append(notify)
        users = [ref for ref, identity in self.sources.items()
                 if self.s.audit.index[identity]['actor'] == 'user'
                 and self.s.audit.index[identity]['kind'] == 'dialogue']
        if users:
            capture = copy.deepcopy(commit)
            capture['properties']['kind'] = {'type': 'string', 'enum': ['capture']}
            capture['properties']['document'] = {'type': 'string', 'enum': ['intentions']}
            capture['properties']['origin'] = {'type': 'string', 'enum': ['user_request']}
            capture['properties']['observed_facts'] = {'type': 'null'}
            capture['properties']['coverage'] = {'type': 'array', 'minItems': 1, 'maxItems': 12,
                'items': obj({'source': {'type': 'string', 'enum': users}, 'intent': S,
                    'state': {'type': 'string', 'enum': ['scheduled', 'waiting_user', 'blocked', 'one_time', 'exploring']},
                    'task_indices': {'type': 'array', 'items': {'type': 'integer', 'minimum': 0}}, 'reason': S})}
            capture['required'].append('coverage')
            variants.append(capture)
            keys = list(self.s.continuity.rules)
            variants.append(obj({'kind': {'type': 'string', 'enum': ['instruction']},
                'key': {'anyOf': [{'type': 'string', 'enum': keys}, {'type': 'null'}]} if keys else {'type': 'null'},
                'mode': {'type': 'string', 'enum': ['remember', 'retract']}, 'quote': S,
                'source': {'type': 'string', 'enum': users}, 'reason': S}))
        references = {'type': 'string', 'enum': list(self.sources)}
        variants.append(obj({'kind': {'type': 'string', 'enum': ['inspect']}, 'source': references,
            'offset': {'type': 'integer', 'minimum': 0},
            'max_tokens': {'type': 'integer', 'minimum': 1, 'maximum': 2000}, 'reason': S}))
        if self.wait_refs:
            variants.append(obj({'kind': {'type': 'string', 'enum': ['wait_state']},
                'wait': {'type': 'string', 'enum': list(self.wait_refs)},
                'state': {'type': 'string', 'enum': ['resolved', 'expired', 'superseded', 'cancelled']},
                'sources': {'type': 'array', 'items': references}, 'reason': S}))
        if self.entries:
            variants.append(obj({'kind': {'type': 'string', 'enum': ['maintain']},
                'entry': {'type': 'string', 'enum': list(self.entries)}, 'content': S,
                'sources': {'type': 'array', 'items': references}, 'reason': S}))
        return schema

    def call(self, value, sources):
        call = super().call(value, sources)
        if call['name'] == 'Instructions.update':
            arguments = json.loads(call['arguments_json'])
            arguments.pop('world_version', None)
            call['arguments_json'] = json.dumps(arguments)
        return call

    def expand(self, wire):
        operation = copy.deepcopy(wire['operation'])
        self.operation = operation
        if operation['kind'] == 'capture':
            from .responsibilities import compile_capture
            return compile_capture(self, operation)
        if operation['kind'] in {'inspect', 'wait_state', 'maintain'}:
            kind = operation['kind']
            sources = [self.evidence(operation['source'])] if kind == 'inspect' else self.refs(operation['sources'])
            if kind == 'inspect':
                name = 'Context.read'
                arguments = {'source_id': sources[0], 'offset': operation['offset'], 'max_tokens': operation['max_tokens']}
            elif kind == 'wait_state':
                row = self.wait_refs[operation['wait']]
                name = 'Waits.update'
                arguments = {'message_event': row['message_event'], 'expected_version': row['version'],
                             'state': operation['state'], 'source_ids': sources, 'reason': operation['reason']}
            else:
                entry = self.entries[operation['entry']]
                name = 'Maintenance.propose'
                arguments = {'path': entry['path'], 'fragment_id': entry['fragment']['fragment_id'],
                    'expected_hash': entry['hash'], 'content': operation['content'],
                    'source_ids': sources, 'reason': operation['reason']}
            output = self.blank(operation['reason'])
            output['tools'] = [{'name': name, 'arguments_json': json.dumps(arguments), 'grant_id': None, 'source_ids': sources}]
            output['action_basis'] = [{'action_key': 'tool:0', 'reason': operation['reason'],
                                     'source_ids': sources, 'memory_refs': [], 'uncertainties': []}]
            return output
        if operation['kind'] == 'instruction':
            from .context import visible_quote
            visible_quote(self, operation['source'], operation['quote'])
            source = self.evidence(operation['source'])
            output = self.blank(operation['reason'])
            output['tools'] = [{'name': 'Instructions.update', 'grant_id': None, 'source_ids': [source],
                'arguments_json': json.dumps({'key': operation['key'], 'mode': operation['mode'],
                    'quote': operation['quote'], 'source_id': source})}]
            output['action_basis'] = [{'action_key': 'tool:0', 'reason': operation['reason'],
                'source_ids': [source], 'memory_refs': [], 'uncertainties': []}]
            return output
        if operation['kind'] == 'notify':
            if operation['origin'] != 'agent_inferred' or not operation['message']:
                raise ValueError('notify requires a sourced inferred matter and an actual update')
            from .context import visible_quote
            for fact in operation['observed_facts'] or []:
                visible_quote(self, fact['source'], fact['quote'])
            translated = {k: v for k, v in operation.items() if k not in {'contact_kind', 'change_summary'}}
            translated['kind'] = 'commit'
            output = super().expand({'operation': translated})
            for matter in output['matters']:
                matter['contact_kind'] = operation['contact_kind']
                matter['change_summary'] = operation['change_summary']
                if operation['contact_kind'] != 'decision':
                    matter['question'] = None
                    matter['status'] = 'open'
            return output
        if operation['kind'] == 'wait' and any('missing_continuation' in r['blockers']
                                              for r in self.payload['continuity']['continuations']):
            raise ValueError('Repair a missing continuation or explicitly pause/retract the affected task before waiting')
        if operation['kind'] == 'commit' and operation.get('origin') == 'agent_inferred':
            from .context import visible_quote
            for fact in operation['observed_facts'] or []:
                visible_quote(self, fact['source'], fact['quote'])
        return super().expand(wire)


