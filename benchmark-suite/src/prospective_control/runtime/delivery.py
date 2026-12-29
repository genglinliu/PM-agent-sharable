"""Effect dispatch: exact payload retries, fresh validation and explicit unknowns."""
import copy
import json

from .ports import NotDispatched, UncertainEffect


class EffectControl:
    def _message_metadata(self, message):
        sources = []; keys = []; delivery_task = None
        for ref in message['causes']:
            row = self.audit.index[ref]
            if row['kind'] == 'model.decision':
                decision = row['data']['decision']
                sources.extend(decision.get('message_source_ids', []))
                keys.extend(t['key'] for t in decision.get('tasks', []) + decision.get('task_results', []))
            elif row['kind'] == 'task.delivery_started':
                key = row['data']['key']; keys.append(key)
                task = self.tasks.rows[key]
                delivery_task = {'key': key, 'version': task['version'], 'occurrence': task['occurrence']}
                sources.extend(task['source_ids'])
        versions = [{'key': k, 'version': self.tasks.rows[k]['version'], 'occurrence': self.tasks.rows[k]['occurrence'],
                     'status': self.tasks.rows[k]['status']}
                    for k in sorted(set(keys)) if k in self.tasks.rows]
        revision = (self.tasks.rows[delivery_task['key']].get('_required_revision', self.intent_revision)
                    if delivery_task else None)
        return {'message_event': message['event_id'], 'text': message['data']['text'],
                'source_ids': list(dict.fromkeys(sources)), 'task_keys': sorted(set(keys)),
                'task_versions': versions, 'delivery_task': delivery_task, 'delivery_revision': revision, 'write': True}

    def recover_completed_deliveries(self):
        for row in list(self.effects.rows.values()):
            if row['kind'] != 'message' or row['status'] != 'completed' or not row.get('delivery_task'):
                continue
            binding = row['delivery_task']; task = self.tasks.rows.get(binding['key'])
            if (not task or any(task[k] != binding[k] for k in ('version', 'occurrence'))
                    or task['pending_result'] is None or row.get('receipt_hold')):
                continue
            event = self.audit.append('agent', 'task.delivery_effects_finished', {
                'key': task['key'], 'version': task['version'], 'effect_id': row['id'],
                'recovered_receipt': True}, (row['event_id'],), ('agent',))
            try:
                self.tasks.mark_delivered(task['key'], task['version'], event,
                    row.get('completed_at', row['updated_at']),
                    row.get('delivery_revision', task.get('_required_revision', self.intent_revision)))
            except (ValueError, PermissionError) as exc:
                held = self.effects.transition(row, 'completed', receipt_hold=True, error=str(exc))
                source = self.audit.append('environment', 'tool.result', {'tool': 'Effect.recovered_receipt',
                    'status': 'ok', 'result': {'effect_id': row['id'], 'delivered': True,
                        'message_event': row['message_event'], 'task': binding},
                    'public_observation': True, 'origin': 'receipt_recovery'}, (held['event_id'],), ('agent',))
                self._queue_task({'key': task['key'], 'version': task['version'], 'kind': 'recovery',
                                  'event_id': source, 'source_ids': [source, task['event_id']]})

    def _validate_message(self, row):
        if row['generation'] != self.owner.generation or row['intent_revision'] != self.intent_revision:
            raise ValueError('Message generation or user revision changed')
        if hasattr(self, 'waits'):
            self.waits.sync()
            wait = self.waits.rows.get(row['message_event'])
            if wait and wait['state'] != 'waiting_user':
                raise ValueError('The queued question has been answered, closed or superseded')
        for binding in row['task_versions']:
            task = self.tasks.rows.get(binding['key'])
            if not task or any(task[k] != binding[k] for k in ('version', 'occurrence')) or task['status'] != binding.get('status', 'active'):
                raise ValueError('Message task was revised, stopped or completed')
        if row['delivery_task']:
            task = self.tasks.rows[row['delivery_task']['key']]
            self.tasks.ready(task['key'], task['version'], self.world.now(),
                             task.get('_required_revision', self.intent_revision))
            pending = task['pending_result']
            if pending.get('triggered_by') == 'event' and any(w['mode'] == 'level' for w in task['watches']):
                if not self.monitors.revalidate(self, self.tasks.public([task['key']])[0], self.world.now(), row['event_id']):
                    raise ValueError('Deferred delivery source cannot be freshly verified')
            self._inferred_contact_updates(task['key'], pending['result'], self.world.now())

    def deliver_message(self, text):
        self.owner.assert_current()
        message = next(r for r in reversed(self.audit.records) if r['kind'] == 'dialogue'
                       and r['actor'] == 'agent' and r['data']['text'] == text)
        row = next((r for r in self.effects.rows.values() if r['kind'] == 'message'
                    and r['message_event'] == message['event_id']), None)
        if row is None:
            row = self.effects.prepare('message', 'user', {'message_event': message['event_id']},
                                       message['event_id'], **self._message_metadata(message))
        return self._dispatch_message(row)

    def recover_outbox(self):
        """A committed but never dispatched message is safe to enqueue, not rerun."""
        for record in list(self.audit.records):
            if record['kind'] != 'communication.committed': continue
            message = record['data']['message_event']
            if any(r['kind'] == 'message' and r['message_event'] == message for r in self.effects.rows.values()): continue
            starts = {r['event_id'] for r in self.audit.records if r['kind'] == 'transport.started'
                      and r['data']['message_event'] == message}
            if any(r['kind'] == 'transport.delivered' and r['data']['attempt'] in starts for r in self.audit.records): continue
            row = self.effects.prepare('message', 'user', {'message_event': message}, message,
                **self._message_metadata(self.audit.index[message]))
            revision = record['data'].get('intent_revision')
            if revision is not None and revision != row['intent_revision']:
                self.effects.transition(row, 'cancelled', error='Superseded before dispatch')

    def _dispatch_message(self, row):
        self.owner.assert_current()
        if row['status'] == 'completed': return {'status': 'delivered', 'effect_id': row['id']}
        if row['status'] == 'unknown': raise UncertainEffect('Message delivery needs reconciliation')
        if row['status'] != 'pending': return {'status': row['status'], 'effect_id': row['id']}
        if row['next_attempt'] > self.world.now(): return {'status': 'pending', 'effect_id': row['id']}
        try:
            self._validate_message(row)
        except (ValueError, PermissionError) as exc:
            self.effects.transition(row, 'cancelled', error=str(exc))
            self.audit.append('agent', 'tool.rejected_before_execution', {'error': str(exc),
                'effect_id': row['id'], 'effects_applied': False}, (row['event_id'],), ('agent',))
            self.agent_due = self.world.now()
            return {'status': 'cancelled', 'effect_id': row['id']}
        row = self.effects.transition(row, 'dispatching', attempts=row['attempts'] + 1)
        attempt = self.audit.append('agent', 'transport.started', {
            **{k: row[k] for k in ('text', 'message_event', 'source_ids', 'task_keys', 'task_versions')},
            'effect_id': row['id']}, (row['event_id'],), ('agent',))
        self.checkpoint()
        try:
            receipt = self.world.environment.send_message(row['text'])
            if isinstance(receipt, dict) and (receipt.get('delivered') is False
                    or receipt.get('status') in {'failed', 'error', 'unknown', 'rejected'}):
                raise UncertainEffect('Transport did not confirm delivery')
        except NotDispatched as exc:
            status = 'pending' if row['attempts'] < 3 else 'failed'
            self.effects.transition(row, status, error=str(exc), next_attempt=self.world.now() + 30)
            self.audit.append('agent', 'transport.not_dispatched', {'attempt': attempt, 'error': str(exc)}, (attempt,), ('agent',))
            if status == 'failed':
                self.paused = True
            self.checkpoint()
            return {'status': status, 'effect_id': row['id']}
        except Exception as exc:
            self.effects.transition(row, 'unknown', error=str(exc))
            self.audit.append('agent', 'transport.uncertain', {'attempt': attempt, 'error': str(exc)}, (attempt,), ('agent',))
            self.paused = True
            self.checkpoint()
            raise
        self.effects.transition(row, 'completed', result=receipt)
        self.audit.append('agent', 'transport.delivered', {'attempt': attempt,
            'text': row['text'], 'receipt': receipt, 'effect_id': row['id']}, (attempt,), ('agent',))
        self.checkpoint()
        return {'status': 'delivered', 'effect_id': row['id']}

    def service_outbox(self):
        self.owner.assert_current()
        if self.effects.unknown():
            raise UncertainEffect('Reconcile unknown effects before servicing pending deliveries')
        self.recover_completed_deliveries()
        for row in list(self.effects.rows.values()):
            if row['kind'] != 'message' or row['status'] != 'pending' or row['next_attempt'] > self.world.now():
                continue
            result = self._dispatch_message(row)
            if result['status'] == 'delivered' and row.get('delivery_task'):
                task = row['delivery_task']; current = self.tasks.rows[task['key']]
                updates = self._inferred_contact_updates(task['key'], current['pending_result']['result'], self.world.now())
                if updates:
                    self.attention.apply(updates, self.effects.rows[row['id']]['event_id'], self.world.now(), True)
                event = self.audit.append('agent', 'task.delivery_effects_finished', {
                    'key': task['key'], 'version': task['version'], 'effect_id': row['id']}, (row['event_id'],), ('agent',))
                self.tasks.mark_delivered(task['key'], task['version'], event, self.world.now(),
                                          current.get('_required_revision', self.intent_revision))
            if result['status'] == 'delivered':
                self._confirm_delivery(row['message_event'])
        self.checkpoint()

    def _confirm_delivery(self, message):
        if any(r['kind'] == 'communication.delivered' and r['data'].get('message_event') == message for r in self.audit.records):
            return
        committed = next((r for r in self.audit.records if r['kind'] == 'communication.committed'
                          and r['data']['message_event'] == message), None)
        if committed:
            self.audit.append('agent', 'communication.delivered', {**committed['data'],
                'meaning': 'Transport confirmed; human reading and task completion remain separate'},
                (committed['event_id'], message), ('agent', 'user'))

    def delivery_is_pending(self, key, version, occurrence):
        return self.effects.pending_task(key, version, occurrence) is not None

    def tool(self, actor, name, arguments, cause, grant=None, sources=(), action_key=None):
        self.owner.assert_current()
        arguments = copy.deepcopy(arguments)
        self.audit.sources(actor, sources)
        local = name.startswith('Memory.') or name in {'Instructions.update', 'Reports.read',
            'Waits.read', 'Waits.update', 'Context.read', 'Context.search', 'Maintenance.propose',
            'Maintenance.read', 'Capabilities.describe', 'Action.propose'}
        call = self.audit.append(actor, 'tool.call', {'name': name, 'arguments': arguments,
            'source_ids': list(sources), 'grant_id': grant, 'action_key': action_key, 'local': local}, (cause,))
        reservation = None; effect = None; dispatched = False; write = False
        try:
            if local:
                result = self._local_tool(name, arguments, cause, sources)
            else:
                cap = next(c for c in self.agent_tools() if c['name'] == name)
                write = cap['write']
                if cap['requires_permission']: self.permissions.check(grant, name, ['*'])
                if cap.get('confirmation_policy') == 'specific' and not self.approvals.permits(name, arguments, grant):
                    raise PermissionError('Exact action confirmation required')
                if write:
                    if self.effects.unknown(): raise UncertainEffect('Unresolved external effects require reconciliation')
                    if arguments.pop('world_version', None) != self.world.version or not sources:
                        raise ValueError('Write requires obtained evidence and current observation version')
                from jsonschema import validate
                schema = copy.deepcopy(cap['arguments'])
                schema.get('properties', {}).pop('world_version', None)
                if 'required' in schema: schema['required'] = [k for k in schema['required'] if k != 'world_version']
                validate(arguments, schema)
                if not write:
                    reservation = self.resources.reserve('query', self.operation_category(actor, cause), actor, call, list(sources))
                effect = self.effects.prepare('tool', name, arguments, call, write=write,
                    call_event=call, source_ids=list(sources), grant_id=grant, reservation=reservation,
                    proposal_id=self.approvals.active['id'] if self.approvals.active else None)
                effect = self.effects.transition(effect, 'dispatching', attempts=1)
                self.checkpoint()
                dispatched = True
                result = self.world.execute(name, arguments, actor)
                if write: self.world.version += 1
                effect = self.effects.transition(effect, 'completed', result=result, world_version=self.world.version)
            outcome = self.audit.append(actor, 'tool.result', {'tool': name, 'status': 'ok', 'result': result,
                'effect_id': effect['id'] if effect else None, 'world_version': self.world.version}, (call, *sources), (actor,))
            if reservation: self.resources.settle(reservation, cause=outcome)
            return outcome
        except Exception as exc:
            status = ('not_dispatched' if isinstance(exc, NotDispatched) else
                      'unknown' if dispatched and write else 'failed' if dispatched else 'rejected')
            if effect:
                self.effects.transition(effect, status, error=str(exc))
            if status == 'unknown': self.paused = True
            outcome = self.audit.append(actor, 'tool.result', {'tool': name, 'status': status,
                'error': str(exc), 'effect_id': effect['id'] if effect else None,
                'world_version': self.world.version}, (call,), (actor,))
            if reservation: self.resources.settle(reservation, error=str(exc), cause=outcome)
            raise
