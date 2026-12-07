"""Markdown semantic memory integrated with the existing prospective controller."""
import copy
import json
from datetime import datetime

from prospective_control.personal_world.contracts import visible_source_ids
from .attention import Attention
from .tasks import TaskStore
from .observations import Monitors
from .memory_files import MemoryFiles, hash_text, INSTRUCTIONS
from .local_commit import BufferedAudit, publish
from .language import response_language


class MarkdownControl:
    def acknowledge_permission_receipts(self, recovered=False):
        """Confirm committed control effects without a model or a task endorsement."""
        if self.memory_mode != 'markdown':
            return
        history = self.audit.history('agent')
        fresh = set(self.turns.context(history, self.memories, self.world.now())['new_user_message_ids'])
        receipts = [row for row in history if row['kind'] in {'permission.grant', 'permission.revoke'}
                    and any(ref in fresh for ref in self.audit.index[row['event_id']]['causes'])]
        language = response_language(self.audit)
        for row in receipts:
            ref = next(ref for ref in self.audit.index[row['event_id']]['causes'] if ref in fresh)
            grant_id = row['event_id'] if row['kind'] == 'permission.grant' else row['data']['grant_id']
            grant = self.permissions.rows[grant_id]
            if row['kind'] == 'permission.revoke':
                text = '\u6240\u9009\u5e94\u7528\u6388\u6743\u5df2\u64a4\u9500。' if language == 'zh' else 'Access to the selected apps has been revoked.'
            elif not grant['active']:
                text = '\u8fd9\u7b14\u5e94\u7528\u6388\u6743\u5df2\u8bb0\u5f55，\u968f\u540e\u5df2\u88ab\u64a4\u9500。' if language == 'zh' else 'This app access grant was recorded and subsequently revoked.'
            elif grant['expires_at'] <= self.world.now():
                text = '\u8fd9\u7b14\u5e94\u7528\u6388\u6743\u5df2\u5230\u671f。' if language == 'zh' else 'This app access grant has expired.'
            else:
                from zoneinfo import ZoneInfo
                until = datetime.fromtimestamp(grant['expires_at'], ZoneInfo('America/Los_Angeles')).strftime('%H:%M')
                text = (f'\u6240\u9009\u5e94\u7528\u6388\u6743\u5df2\u751f\u6548，\u6709\u6548\u81f3\u6d1b\u6749\u77f6\u65f6\u95f4 {until}。' if language == 'zh' else
                        f'Access to the selected apps is active until {until} Los Angeles time.')
            event = self.audit.append('runner', 'permission.receipt', {
                'source_input': ref, 'permission_event': row['event_id'], 'grant_id': grant_id,
                'expires_at': grant['expires_at'], 'recovered': recovered,
                'generator': 'runtime_permission_receipt_v2', 'response_language': language, 'model_calls': 0},
                (row['event_id'], self.session_event), ('agent', 'user'))
            self.dialogue(text, event, 'assistant', action_key='permission_receipt')
            self.turns.control_receipts[ref] = event
        if receipts:
            # Do not move the delivery cursor or discharge another pending request.
            self.turns.rejections = 0
            self.compact_blocked = None
            payload = self.payload()
            self.agent_due = self.world.now() if payload['turn']['pending_input_ids'] or self.pending_task_jobs else None

    def init_markdown(self, snapshot):
        self.memory_files = None
        self.local_commit_pending = None
        if self.memory_mode != 'markdown':
            return
        saved = (snapshot or {}).get('memory_files')
        self.memory_files = MemoryFiles(self.workspace, self.audit, saved, self.model_name)
        self.memory_files.initialize(self.memories.rows, self.attention.rows, self.session_event)
        if not saved:
            for row in self.attention.rows.values():
                row['memory_refs'] = [{'path': 'intentions.md',
                    'fragment_id': 'matter-' + hash_text(row['key'])[:16],
                    'content_hash': self.memory_files.docs['intentions.md']['content_hash'],
                    'read_event_id': self.memory_files.docs['intentions.md']['event_id']}]
        self.memories.rows = {}
        self.project_matters()

    def agent_tools(self):
        result = super().agent_tools()
        from .approvals import Approvals
        from prospective_control.personal_world.contracts import obj, S
        catalog = {'name':'Capabilities.describe','app':'Capabilities','description':'Find public operation definitions; returns no app data and grants no access.',
                   'arguments':obj({'query':S}),'write':False,'requires_permission':False,'native_roles':['app'],'permission_target':'*'}
        return result + (MemoryFiles.tools() + Approvals.tools() + [catalog] if self.memory_mode == 'markdown' else [])

    @staticmethod
    def delivered_memory(payload):
        reads = list(payload.get('memory_context', {}).get('reads', []))
        for row in payload['history']:
            if (row['kind'] == 'tool.result' and row['data'].get('status') == 'ok'
                    and row['data'].get('tool', '').startswith('Memory.')):
                reads.append(row['data']['result'])
        return reads

    def memory_payload(self, payload):
        if self.memory_mode != 'markdown':
            return payload
        now = self.world.now()
        jobs = {job['key'] for job in payload['task_jobs']}
        preferred = [ref for row in payload['tasks'] if row['key'] in jobs for ref in row.get('memory_refs', [])]
        due = [row for row in self.memory_files.reviews.values() if row['status'] == 'active'
               and row['review_at'] is not None and row['review_at'] <= now and not self.review_blocked(row)]
        preferred.extend(due)
        navigation = self.memory_files.read('INDEX.md', max_tokens=800)
        reads, seen, remaining = [navigation], set(), 1800
        incomplete = navigation['snippets'][0]['truncated']
        for ref in preferred:
            key = (ref['path'], ref['fragment_id'])
            if key in seen:
                continue
            seen.add(key)
            if remaining < 900:
                incomplete = True
                break
            text = self.memory_files.text(ref['path'])
            if not any(f['fragment_id'] == ref['fragment_id'] for f in self.memory_files.fragments(text)):
                incomplete = True
                continue
            read = self.memory_files.read(ref['path'], fragment_id=ref['fragment_id'], max_tokens=min(900, remaining))
            reads.append(read)
            snippet = read['snippets'][0]
            remaining -= self.memory_files.tokens.count(json.dumps(snippet, ensure_ascii=False))
            incomplete |= snippet['truncated']
        payload['memory_context'] = {'reads': reads,
            'coverage_incomplete': incomplete,
            'tokenizer': self.memory_files.tokens.encoding.name,
            'tokenizer_policy': self.memory_files.tokens.policy}
        payload['memories'] = []
        # UI-generated control receipts are observations, not unanswered requests.
        # Treating a grant receipt as a question repeatedly wakes an assistant
        # that already asked its real question and is waiting for the user.
        controls={'human.permission','human.action_decision','human.finance_decision'}
        candidates=dict.fromkeys([*self.turns.pending,*payload['turn']['new_user_message_ids']])
        payload['turn']['pending_input_ids']=[ref for ref in candidates if not any(
            self.audit.index.get(cause,{}).get('kind') in controls
            for cause in self.audit.index[ref]['causes'])]
        if due and 'scheduled_review' not in payload['turn']['wake_reasons']:
            payload['turn']['wake_reasons'].append('scheduled_review')
        return payload

    def memory_tool(self, name, arguments, source, sources):
        if self.memory_mode != 'markdown':
            raise ValueError('Markdown memory is not enabled')
        # Tool access can only use records delivered to its actual model request.
        decision = self.audit.index[source]
        response = self.audit.index[decision['causes'][0]]
        request = self.audit.index[response['causes'][0]]
        payload = request['data'].get('runtime_input', request['data']['input'])
        if name == 'Memory.list':
            result = self.memory_files.listing()
        elif name == 'Memory.search':
            result = self.memory_files.search(**arguments)
        elif name == 'Memory.read':
            args = dict(arguments)
            args['name'] = args.pop('path')
            result = self.memory_files.read(**args)
        elif name == 'Memory.read_source':
            result = self.memory_files.read_source(arguments['source_id'], self.delivered_memory(payload))
        else:
            raise ValueError('Unknown memory operation')
        return result

    def preflight_memory(self, decision, payload):
        compact=getattr(getattr(self,'model',None),'protocol_adapter',None) is not None
        jobs={j['key'] for j in payload['task_jobs']}
        handled={r['key'] for r in decision['tasks']+decision['task_results']}
        if (compact and jobs and not payload['turn']['pending_input_ids']
                and decision['message'] and not jobs.intersection(handled)):
            raise ValueError('This message leaves the triggering task job unhandled; use result for that task, with a message only when useful, or continue preparation silently')
        if (compact and decision['handled_input_ids'] and not decision['message']):
            raise ValueError('Internal state updates cannot discharge communication without an actual message')
        if decision['memories']:
            raise ValueError('Markdown mode uses memory_updates; legacy memories must be empty')
        if not set(decision['handled_input_ids']) <= set(payload['turn']['pending_input_ids']):
            raise ValueError('Acknowledge only pending inputs actually delivered in this request')
        if decision['tools'] and decision['handled_input_ids']:
            raise ValueError('Observe tool results before acknowledging the related input; keep it pending for now')
        if decision['tools'] and any(row['operation'] == 'complete' for row in decision['task_results']):
            raise ValueError('Complete an occurrence only after observing effects, in a later decision')
        reads = self.delivered_memory(payload)
        for read in reads:
            for snippet in read.get('snippets', []):
                self.memory_files.text(snippet['path'])
        changes = self.memory_files.prepare(decision['memory_updates'], reads)
        required = {'tool:' + str(i) for i in range(len(decision['tools']))}
        required.update('memory:' + row['path'] for row in decision['memory_updates'])
        required.update('task:' + row['key'] for row in decision['tasks'])
        required.update('matter:' + row['key'] for row in decision['matters'])
        if decision['message'] is not None:
            required.add('message')
        for row in decision['task_results']:
            if row['operation'] == 'prepared':
                if row['message'] is not None:
                    required.add('prepared:' + row['key'] + ':message')
                required.update(f"prepared:{row['key']}:tool:{i}" for i in range(len(row['tools'])))
        bases = {row['action_key']: row for row in decision['action_basis']}
        if set(bases) != required or len(bases) != len(decision['action_basis']):
            raise ValueError('Each action needs one exact action_basis entry: ' + ', '.join(sorted(required)))
        for basis in bases.values():
            if not basis['reason'].strip() or not basis['source_ids']:
                raise ValueError('Action basis needs a brief reason and actual evidence')
            self.memory_files.validate_refs(basis['memory_refs'], reads, changes)
        changed = {row['path']: row['content'] for row in changes}
        for result in decision['task_results']:
            old = self.tasks.rows.get(result['key'], {})
            if result['operation'] in {'confirm', 'prepared', 'complete'}:
                for ref in old.get('memory_refs', []):
                    text = changed.get(ref['path']) or self.memory_files.text(ref['path'])
                    if not any(f['fragment_id'] == ref['fragment_id'] for f in self.memory_files.fragments(text)):
                        raise ValueError('Task memory fragment was removed; revise or retract the task instead of confirming it')
        for row in decision['tasks'] + decision['matters']:
            refs = row['memory_refs']
            old = (self.tasks.rows if row in decision['tasks'] else self.attention.rows).get(row['key'])
            if not refs and (old is None or row.get('status') == 'active'):
                raise ValueError('New intentions/matters and active task updates require grounded memory_refs')
            self.memory_files.validate_refs(refs, reads, () if row['status'] in {'retracted', 'resolved', 'dismissed'} else changes)
            if row in decision['matters']:
                texts = []
                for ref in refs:
                    text = changed.get(ref['path']) or self.memory_files.text(ref['path'])
                    texts.extend(f['text'] for f in self.memory_files.fragments(text) if f['fragment_id'] == ref['fragment_id'])
                semantic = [row['text'], *(e['claim'] for e in row['evidence']), *([row['question']] if row['question'] else [])]
                if any(value.strip() and not any(value.strip() in text for text in texts) for value in semantic):
                    raise ValueError('Matter narrative/claims/question must be a projection of its Markdown fragment')
        # The general source validator already checks this request's exact IDs.
        if any(ref not in visible_source_ids(payload) for row in decision['memory_updates'] for ref in row['source_ids']):
            raise ValueError('Memory update cites a source not actually delivered')

    def project_matters(self):
        if self.memory_files is None:
            return
        for row in self.attention.rows.values():
            texts = []
            for ref in row.get('memory_refs', []):
                text = self.memory_files.text(ref['path'])
                texts.extend(f['text'] for f in self.memory_files.fragments(text) if f['fragment_id'] == ref['fragment_id'])
            if texts:
                if not any(row['text'].strip() in text for text in texts):
                    lines = [line.strip() for text in texts for line in text.splitlines()
                             if line.strip() and not line.startswith(('#', 'Sources:', 'Status:', 'Kind:'))]
                    row['text'] = lines[0] if lines else 'Review the current intention'
                row['evidence'] = [e for e in row['evidence'] if any(e['claim'] in text for text in texts)]
                if row.get('question') and not any(row['question'] in text for text in texts):
                    row['question'] = None

    def commit_markdown(self, decision, source, payload):
        """Preflight on copies, fsync one commitment, then publish before effects."""
        changes = self.memory_files.prepare(decision['memory_updates'], self.delivered_memory(payload))
        staged = copy.copy(self)
        staged.audit = BufferedAudit(self.audit)
        staged.tasks = TaskStore(staged.audit, self.tasks.snapshot())
        staged.monitors = Monitors(staged.audit, self.monitors.snapshot())
        staged.attention = copy.copy(self.attention)
        staged.attention.__dict__ = {k: copy.deepcopy(v) for k, v in self.attention.__dict__.items() if k != 'audit'}
        staged.attention.audit = staged.audit
        staged.pending_task_jobs = copy.deepcopy(self.pending_task_jobs)
        staged.turns = copy.copy(self.turns)
        staged.turns.audit = staged.audit
        local_decision = copy.deepcopy(decision)
        changed = {row['path']: row for row in changes}
        for row in local_decision['tasks'] + local_decision['matters']:
            for ref in row['memory_refs']:
                if ref['path'] in changed and any(f['fragment_id'] == ref['fragment_id']
                        for f in self.memory_files.fragments(changed[ref['path']]['content'])):
                    ref.update(content_hash=hash_text(changed[ref['path']]['content']), read_event_id='@commit')
        staged.apply_tasks(local_decision, source, payload, True)
        staged.attention.apply(local_decision['matters'], source, self.world.now(), local_decision['message'] is not None)
        staged._cancel_resolved_matter_tasks(local_decision['matters'], source)
        staged._sync_matter_tasks(source)
        if hasattr(staged, 'validate_continuation'):
            staged.validate_continuation(local_decision, payload, source=source)
        if any(row['path'] in {'user.md', 'intentions.md'} for row in changes):
            handled = {row['key'] for row in local_decision['tasks'] + local_decision['task_results']}
            affected = [key for key, row in staged.tasks.rows.items() if row['status'] == 'active' and key not in handled]
            if affected:
                staged.note_user_revision(source, affected)
        if local_decision['message'] is not None:
            message=staged.audit.append('agent', 'dialogue', {'role': 'assistant', 'text': local_decision['message'], 'action_key': 'message'},
                                (source, *local_decision['message_source_ids']), ('agent', 'user'))
            staged.audit.append('agent','communication.committed',{'message_event':message,
                'disposition':getattr(getattr(self.model,'protocol_adapter',None),'disposition','update'),
                'intent_revision': staged.intent_revision,
                'handled_inputs':local_decision['handled_input_ids'],'meaning':'Local message committed; transport has not yet been confirmed'},
                (source,message,*local_decision['handled_input_ids']),('agent','user'))
        staged.turns.commit(payload, source, local_decision)
        memory_state = self.memory_files.snapshot()
        for row in changes:
            memory_state['documents'][row['path']] = {'content_hash': hash_text(row['content']),
                'event_id': '@commit', 'source_ids': row['source_ids']}
        delivered_at = datetime.fromisoformat(payload['current_time']).timestamp()
        for review in memory_state['legacy_reviews'].values():
            if (review['status'] == 'active' and review['review_at'] is not None
                    and review['review_at'] <= delivered_at and not self.review_blocked(review)):
                review['review_at'] = None
        state = {**staged.task_snapshot(), 'attention': staged.attention.snapshot(),
                 'turn_state': staged.turns.snapshot(), 'memory_files': memory_state, 'memories': {},
                 'resources': self.resources.snapshot()}
        event = self.audit.append('agent', 'memory.local_commit', {'changes': changes,
            'events': staged.audit.records, 'after_state': state, 'model_decision': source,
            'external_effects_included': False}, (source,))
        self.local_commit_pending = event
        committed = publish(self.audit, self.audit.index[event], self.workspace)
        self.install_markdown_state(committed)
        self.local_commit_pending = None
        self.audit.append('runner', 'memory.local_published', {'commit': event}, (event,))
        self.checkpoint()
        if local_decision['message'] is not None:
            delivery = self.deliver_message(local_decision['message'])
            if isinstance(delivery, dict) and delivery.get('status') != 'delivered':
                self.audit.append('agent', 'communication.queued', {'delivery': delivery}, (source,), ('agent',))
                return
            message = next(r['event_id'] for r in reversed(self.audit.records)
                           if r['kind'] == 'dialogue' and r['actor'] == 'agent' and source in r['causes'])
            self.audit.append('agent', 'communication.delivered', {'message_event': message,
                'disposition': getattr(getattr(self.model, 'protocol_adapter', None), 'disposition', 'update'),
                'handled_inputs': local_decision['handled_input_ids'],
                'meaning': 'Transport returned successfully; user reading and semantic value are separately evaluated'},
                (source, message), ('agent', 'user'))
            self.checkpoint()

    def install_markdown_state(self, state):
        self.tasks = TaskStore(self.audit, state['task_store'])
        self.monitors = Monitors(self.audit, state['monitors'])
        attention = self.attention
        self.attention = Attention(self.audit, state['attention'])
        for key in ('cycle', 'cycle_queries', 'cycle_pages', 'cycle_sources', 'review_event', 'state'):
            setattr(self.attention, key, copy.deepcopy(getattr(attention, key)))
        self.intent_revision = state['intent_revision']
        self.pending_task_jobs = state['task_jobs']
        self.revision_pending = state['revision_pending']
        self.turns.cursor = state['turn_state']['cursor']
        self.turns.pending = state['turn_state']['pending_input_ids']
        self.turns.rejections = state['turn_state']['rejections']
        self.turns.activation = False
        self.memory_files.docs = state['memory_files']['documents']
        self.memory_files.reviews = state['memory_files']['legacy_reviews']
        self.project_matters()

    def next_markdown_review(self):
        if self.memory_files is None:
            return None
        return min((r['review_at'] for r in self.memory_files.reviews.values()
                    if r['status'] == 'active' and r['review_at'] is not None
                    and not self.review_blocked(r)), default=None)

    def review_blocked(self, row):
        return any(key not in self.memory_files.reviews or self.memory_files.reviews[key]['status'] in {'paused', 'retracted'}
                   or self.review_blocked(self.memory_files.reviews[key]) for key in row['depends_on'])
