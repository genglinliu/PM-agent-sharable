"""Public, versioned projections for short runs with continuing responsibility.

Tasks, monitors, memory and approvals remain the authorities. This module owns
only verbatim user rules; progress and reports are derived from existing records.
It neither reads an environment nor advances its clock.
"""
import copy
import json
import uuid

from prospective_control.personal_world.contracts import obj, S, NS, SS, visible_source_ids
from prospective_control.human_workspace.tasks import timestamp


INSTRUCTIONS = '''
CONTINUING RUNS: continuity is a bounded projection, not a new task database.
Inspect continuation paths and gaps. An accepted ongoing responsibility needs a
real task/event, a future review, an identified user/approval wait, or an honest
blocker. Repair invalid paths; do not invent obligations or gratuitous follow-ups.
instructions contains verbatim user rules with their stated scope; inferred notes
never acquire instruction authority. Use instruction only to retain an EXPLICIT
user behavior rule/correction, quoting the COMPLETE delivered user message exactly
so scope and negation are retained. It grants
no access and never replaces app grants or specific approval. Replace/retract a
rule when the user explicitly changes it. Keep this bootstrap small.
progress binds actual task versions/occurrences, completion conditions and known
receipts. A prior delivery is not proof of semantic completion. Inspect linked
memory for interpretation/unknowns and refresh external facts when needed.
reported contains confirmed transport receipts, not proof the user read a message.
unknown deliveries must be reconciled, never blindly repeated. Compare substance,
source changes and deadlines; repeated wording alone is not new information.
Reports.read pages the permitted report ledger when the bounded view is incomplete.
notify commits a sourced inferred matter with an information/result/risk update
that needs no answer, or a decision request that does. Continue quietly when no
useful interruption is due. Windows, evidence novelty, cooldown and budgets still
apply. Notification type grants no authorization. User-delegated reports retain
their own deadlines. Waiting on one proposal does not block unrelated work;
approval is always revalidated against current state before execution.
'''+'''
inspect pages an obtained source whose body was offloaded; Context.search finds
public historical sources within the native history window. Metadata is not a
read body; never quote offloaded text before reading it. Current user rules and
pending user messages are never silently truncated.
wait_state explicitly closes/supersedes a question using actual evidence; it
does not complete the underlying goal. maintain writes an unverified, bounded
memory-edit proposal only. It cannot publish edits or change instructions/grants.
'''


def tools():
    return [
        {'name': 'Instructions.update', 'app': 'Instructions',
         'description': 'Retain/revise/retract an explicit verbatim user behavior rule. Prefer the instruction operation.',
         'arguments': obj({'key': NS, 'mode': {'type': 'string', 'enum': ['remember', 'retract']},
                           'quote': S, 'source_id': S}), 'write': True, 'requires_permission': False,
         'native_roles': ['app'], 'permission_target': '*'},
        {'name': 'Reports.read', 'app': 'Reports',
         'description': 'Read confirmed or uncertain message deliveries, with pagination; no external data or read acknowledgement.',
         'arguments': obj({'task_key': NS, 'offset': {'type': 'integer', 'minimum': 0},
                           'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10}}),
         'write': False, 'requires_permission': False, 'native_roles': ['app'], 'permission_target': '*'}]


def runtime_tools():
    def tool(name, fields, write=False):
        return {'name': name, 'app': name.split('.')[0], 'description': name + ' over own public runtime state; no external access or authorization.',
            'arguments': obj(fields), 'write': write, 'requires_permission': False,
            'native_roles': ['app'], 'permission_target': '*'}
    integer = {'type': 'integer', 'minimum': 0}
    return [tool('Context.read', {'source_id': S, 'offset': integer, 'max_tokens': {'type': 'integer', 'minimum': 1, 'maximum': 2000}}),
        tool('Context.search', {'query': S, 'offset': integer, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 12}}),
        tool('Waits.read', {'include_closed': {'type': 'boolean'}, 'offset': integer, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 16}}),
        tool('Waits.update', {'message_event': S, 'expected_version': integer, 'state': {'type': 'string', 'enum': ['resolved','expired','superseded','cancelled']},
            'source_ids': SS, 'reason': S}, True),
        tool('Maintenance.propose', {'path': S, 'fragment_id': S, 'expected_hash': S, 'content': S, 'source_ids': SS, 'reason': S}, True),
        tool('Maintenance.read', {})]



class Continuity:
    def __init__(self, session, saved=None):
        self.s = session
        self.rules = copy.deepcopy((saved or {}).get('rules', {}))
        self.report_floor = (saved or {}).get('report_floor', 0)
        # Replay durable local rule records, including a crash before checkpoint.
        for row in session.audit.records:
            if row['kind'] == 'instruction.recorded':
                self.rules[row['data']['rule']['key']] = {**copy.deepcopy(row['data']['rule']),
                                                         'event_id': row['event_id']}

    def snapshot(self):
        return {'rules': copy.deepcopy(self.rules), 'report_floor': self.report_floor}

    def update_rule(self, key, mode, quote, source_id, *, cause, payload):
        if self.s.read_only_memory:
            raise PermissionError('Persistent memory is read-only in this branch')
        if mode not in {'remember', 'retract'}:
            raise ValueError('Unknown instruction update')
        if source_id not in visible_source_ids(payload):
            raise ValueError('Instruction requires an actually delivered user source')
        source = self.s.audit.index[source_id]
        if (source['actor'] != 'user' or source['kind'] != 'dialogue'
                or not quote.strip() or quote.strip() != source['data']['text'].strip()):
            raise ValueError('Instructions require the complete user message, retaining scope and negation; never tool text or inference')
        if key is not None and key not in self.rules:
            raise ValueError('Unknown rule; use its current issued key')
        if mode == 'retract' and key is None:
            raise ValueError('Retraction must name an existing rule')
        if key is None and mode == 'remember':
            existing = next((r for r in self.rules.values() if r['status'] == 'active'
                             and r['text'] == quote), None)
            if existing:
                return copy.deepcopy(existing)
        key = key or 'rule-' + uuid.uuid4().hex[:12]
        old = self.rules.get(key, {})
        rule = {'key': key, 'version': old.get('version', 0) + 1,
                'status': 'active' if mode == 'remember' else 'retracted',
                'text': quote, 'source_id': source_id, 'scope': 'only_as_stated_by_user',
                'updated_at': self.s.world.now()}
        proposed = {**self.rules, key: rule}
        active = [r for r in proposed.values() if r['status'] == 'active']
        content = [{k: v for k, v in r.items() if k != 'event_id'} for r in active]
        if len(active) > 24 or self.s.memory_files.tokens.count(json.dumps(content, ensure_ascii=False)) > 1400:
            raise ValueError('Instruction bootstrap is full; revise/retract superseded rules without dropping active constraints')
        event = self.s.audit.append('agent', 'instruction.recorded', {'rule': rule, 'previous': old or None},
                                    (cause, source_id), ('agent',))
        self.rules[key] = {**rule, 'event_id': event}
        self.s.note_user_revision(event)
        return copy.deepcopy(self.rules[key])

    def reports(self, task_key=None, offset=0, limit=6):
        if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
                or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10):
            raise ValueError('Reports need a nonnegative offset and limit 1..10')
        structured = getattr(self.s, 'effects', None)
        reports = []
        if structured is not None:
            reports = [{'event_id': r['event_id'], 'message_event': r['message_event'], 'text': r['text'],
                'time': r['created_at'], 'status': {'completed': 'delivered', 'dispatching': 'unknown'}.get(r['status'], r['status']),
                'source_ids': r['source_ids'], 'task_keys': r['task_keys'], 'task_versions': r['task_versions']}
                for r in reversed(list(structured.rows.values())) if r['kind'] == 'message'
                and self.s.audit.index[r['message_event']]['sequence'] >= self.report_floor
                and (task_key is None or task_key in r['task_keys'])]
        rows = self.s.audit.records
        terminals = {r['data']['attempt']: r for r in rows
                     if r['kind'] in {'transport.delivered', 'transport.uncertain'} and 'attempt' in r['data']}
        for row in reversed(rows[self.report_floor:]):
            if row['kind'] != 'transport.started' or row['data'].get('effect_id'):
                continue
            data = row['data']
            if task_key is not None and task_key not in data['task_keys']:
                continue
            terminal = terminals.get(row['event_id'])
            reports.append({'event_id': terminal['event_id'] if terminal else row['event_id'],
                'message_event': data['message_event'], 'text': data['text'], 'time': row['time'],
                'status': 'delivered' if terminal and terminal['kind'] == 'transport.delivered' else 'unknown',
                'source_ids': data['source_ids'], 'task_keys': data['task_keys'],
                'task_versions': data['task_versions']})
        reports.sort(key=lambda r: self.s.audit.index[r['message_event']]['sequence'], reverse=True)
        selected = reports[offset:offset + limit]
        return {'items': selected, 'total': len(reports),
                'next_offset': offset + len(selected) if offset + len(selected) < len(reports) else None}

    def paths(self, tasks=None, session=None):
        s = session or self.s; now = s.world.now(); result = []
        for row in s.tasks.rows.values() if tasks is None else tasks:
            if row['status'] not in {'active', 'paused'}:
                continue
            key = row['key']; internal = s.tasks.rows[key]; paths = []; blockers = []
            jobs = [j for j in s.pending_task_jobs.values() if j['key'] == key
                    and j['version'] == row['version'] and j.get('occurrence') == row['occurrence']]
            if row['status'] == 'paused': blockers.append('paused')
            if s.tasks.blocked(key): blockers.append('dependency_blocked')
            expires = timestamp(row.get('expires_at'))
            if expires is not None and expires <= now: blockers.append('expired')
            if jobs: paths.append({'kind': 'queued_work', 'at': now})
            if row.get('phase') in {'failed', 'expired', 'deadline_missed'}:
                blockers.append(row['phase'])
            retry = internal.get('_retry_at')
            if retry is not None: paths.append({'kind': 'follow_up', 'at': retry})
            elif row.get('due_at') is not None:
                paths.append({'kind': 'scheduled', 'at': timestamp(row['due_at'])})
            for watch in row.get('watches', []):
                monitor = next((m for m in s.monitors.public()
                                if m['task_key'] == key and m['watch_id'] == watch['id']), None)
                cap = next((c for c in s.world.catalog('agent') if c['name'] == watch['tool']), None)
                permitted = cap is not None
                if cap and cap['requires_permission']:
                    try: s.permissions.check(watch['grant_id'], watch['tool'], ['*'])
                    except (ValueError, PermissionError): permitted = False
                if not permitted:
                    blockers.append('source_permission_unavailable')
                elif monitor and monitor['status'] in {'active', 'error'} and monitor['next_at'] is not None:
                    paths.append({'kind': 'monitor', 'at': monitor['next_at']})
                    if monitor['status'] == 'error': blockers.append('source_read_error')
                else: blockers.append('monitor_unavailable')
            if not paths and not blockers: blockers.append('missing_continuation')
            result.append({'task_key': key, 'version': row['version'], 'occurrence': row['occurrence'],
                'status': row['status'], 'completion_condition': row.get('completion_condition'),
                'paths': paths, 'blockers': list(dict.fromkeys(blockers)),
                'memory_refs': copy.deepcopy(row.get('memory_refs', []))})
        return result

    def context(self, payload):
        s = self.s
        paths = self.paths(payload['tasks'])
        progress = []
        for row in payload['tasks']:
            receipts = [r for r in s.tasks.receipts.values() if r['key'] == row['key']]
            last = max(receipts, key=lambda r: r['delivered_at'], default=None)
            progress.append({'task_key': row['key'], 'version': row['version'], 'occurrence': row['occurrence'],
                'status': row['status'], 'phase': row['phase'], 'completion_condition': row.get('completion_condition'),
                'last_delivery': copy.deepcopy(last), 'memory_refs': copy.deepcopy(row.get('memory_refs', []))})
        waiting = [{'id': r['id'], 'event_id': r['event_id'], 'status': r['status'],
                    'expires_at': r['expires_at'], 'tool': r['tool'],
                    'expired': r['expires_at'] <= s.world.now(), 'valid_now': r['valid_now'],
                    'invalid_reason': r['invalid_reason']}
                   for r in s.approvals.public() if r['status'] in {'pending', 'uncertain'}]
        user_waits = s.waits.view()['items']
        reports = self.reports()
        # Bounded notification input, with explicit omission and a paging tool.
        remaining = 1500; items = []
        for item in reports['items']:
            size = s.memory_files.tokens.count(json.dumps(item, ensure_ascii=False))
            if size > remaining: break
            items.append(item); remaining -= size
        rules = [copy.deepcopy(r) for r in self.rules.values() if r['status'] == 'active']
        return {'instructions': rules, 'continuations': paths, 'background': self.background(payload['matters']), 'progress': progress,
                'pending_approvals': waiting[:16], 'user_waits': user_waits, 'reported': items,
                'effects': s.effects.view(), 'maintenance': {'proposal_only': True, 'count': len(s.maintenance.rows())},
                'coverage': {'tasks_total': sum(r['status'] in {'active', 'paused'} for r in s.tasks.rows.values()),
                    'tasks_shown': len(paths), 'approvals_total': len(waiting),
                    'reports_total': reports['total'], 'reports_shown': len(items),
                    'reports_incomplete': len(items) < reports['total']}}

    def background(self, matters):
        """Separate unaccepted hypotheses and legacy memory reviews from tasks."""
        s = self.s; result = []; now = s.world.now()
        discovery = (s.attention.policy['enabled'] and s.attention.state != 'budget_exhausted'
                     and s.attention.sources_available(s))
        for row in matters:
            if row['status'] in {'resolved', 'dismissed'}: continue
            paths = []
            review = timestamp(row.get('review_at'))
            if review is not None: paths.append({'kind': 'matter_review', 'at': review})
            if row['status'] == 'awaiting_user' and row.get('question'):
                paths.append({'kind': 'waiting_user', 'at': None})
            for key in row['task_keys']:
                task = s.tasks.rows.get(key)
                if task and task['status'] == 'active':
                    paths.append({'kind': 'linked_task', 'task_key': key, 'version': task['version']})
            if not paths and discovery:
                paths.append({'kind': 'bounded_discovery', 'at': s.attention.next_due(now)})
            result.append({'kind': 'matter', 'key': row['key'], 'origin': row['origin'],
                'status': row['status'], 'paths': paths,
                'blockers': [] if paths else ['no_autonomous_review'],
                'meaning': 'Sourced matter; not automatically an accepted user commitment'})
        for key, row in list(s.memory_files.reviews.items())[:16]:
            if row['status'] != 'active': continue
            result.append({'kind': 'memory_review', 'key': key, 'status': row['status'],
                'paths': [{'kind': 'memory_review', 'at': row['review_at']}] if row['review_at'] is not None else [],
                'blockers': ['dependency_blocked'] if s.review_blocked(row) else []})
        return result

    def checked(self, cause):
        paths = self.paths()
        return self.s.audit.append('agent', 'continuity.checked', {
            'continuations': paths, 'background': self.background(self.s.attention.public()),
            'meaning': 'Mechanical continuation coverage, not semantic fulfillment'}, (cause,))
