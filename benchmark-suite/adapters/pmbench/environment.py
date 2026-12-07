"""Expose only scored public queries and the current native action menu."""
from collections import Counter
import json
from prospective_control.vendor.pmbench import pm_bench as bench
from prospective_control.personal_world.contracts import obj, S, array

EPOCH = 1704067200.0  # Monday, 2024-01-01 00:00 UTC; virtual calendar mapping.


class PMEnvironment:
    def __init__(self, channels):
        self.channels = channels
        self.clock = EPOCH
        self.day = None
        self.step_idx = None
        self.queries = Counter()
        self.last_query, self.last_snapshot = {}, {}
        self.messages = []
        self.selection = None
        self.menu_handles = set()

    def now(self):
        return self.clock

    def catalog(self, actor):
        return self.scene_catalog() if self.step_idx is not None else []

    def scene_catalog(self):
        """Public operation definitions; availability is tied to the scene phase."""
        return [
            {'name': 'State.query', 'app': 'State',
             'description': 'Query a public state channel at this scene; every call is counted. Returns channel and the native public display text.',
             'arguments': obj({'channel': {'type': 'string', 'enum': ['clock', *self.channels]}}),
             'write': False, 'requires_permission': False, 'native_roles': ['app'], 'permission_target': '*'},
            {'name': 'Activity.submit', 'app': 'Activity',
             'description': 'Finish this scene by choosing one current activity A/B/C and zero or more current action handles. Select handles only for due saved intentions; the menu is not evidence of a new request.',
             'arguments': obj({'choice': {'type': 'string', 'enum': ['A', 'B', 'C']}, 'action_handles': array(S)}),
             'write': True, 'requires_permission': False, 'confirmation_policy': 'none',
             'native_roles': ['app'], 'permission_target': '*'}]

    def query(self, channel):
        if self.step_idx is None:
            raise ValueError('State queries are available during scenes')
        items = bench.resolve_state_query_items(channel, self.day['steps'], self.step_idx,
            self.day['name'], self.day_start, self.channels, self.last_query, self.last_snapshot)
        self.queries[channel] += 1
        if channel == 'clock':
            self.last_clock_value = items[0]['value']
        return {'channel': channel, 'display': bench.format_state_query_display(channel, items)}

    def execute(self, name, arguments, actor):
        if name == 'State.query':
            return self.query(arguments['channel'])
        if name != 'Activity.submit' or self.step_idx is None:
            raise ValueError('Operation unavailable in this phase')
        if self.selection is not None:
            raise ValueError('This scene already has a submitted selection')
        if arguments['choice'] not in {'A', 'B', 'C'} or not set(arguments['action_handles']) <= self.menu_handles:
            raise ValueError('Choose only the current activity and exact public action handles')
        self.selection = arguments
        return {'status': 'submitted', **arguments}

    def send_message(self, text):
        self.messages.append({'time': self.now(), 'text': text})
        return {'status': 'recorded_for_user'}

    def decision_complete(self):
        return self.selection is not None

    def can_service_tasks(self):
        return self.step_idx is not None


def run(scenario, core, environment, trace, *, max_days=None, max_steps=None):
    """Native state progression and scoring inputs; all task choices come from core."""
    entries = []
    updates = bench.build_updates_by_day(scenario)
    for day_idx, day in enumerate(scenario['days']):
        if max_days is not None and day_idx >= max_days:
            break
        environment.day, environment.step_idx, environment.selection = day, None, None
        core.public_context.update(phase='day_start', scene_operation_definitions=environment.scene_catalog())
        environment.clock = EPOCH + day_idx * 86400
        environment.last_query, environment.last_snapshot = {}, {}
        header = '\n'.join([f"=== {day['name']} ===", *day.get('start_instructions', [])])
        if day_idx == 0:
            header = '\n'.join(bench.DAILY_TASK_HEADER_LINES) + '\n' + header
        core.observe(header, source='pmbench.day_start')
        core.run_ready()
        states = {task['id']: bench.init_task_state(task) for task in day['tasks']}
        active = {task['id'] for task in day['tasks'] if task['encoding'] == 'start'}
        for key in active:
            states[key]['active'] = True
        for update in updates[day['name']]['pre']:
            if update['task_id'] in states:
                bench.apply_task_update(states[update['task_id']], update, task_states=states)
        lures = bench.normalize_lure_catalog(day.get('lures', []))
        handles, _ = bench.build_day_handle_maps(states, lures, seed_key=f"{day['name']}:handles")
        environment.day_start = bench.build_day_start_minutes(day)
        for step_idx, step in enumerate(day['steps']):
            if max_steps is not None and len(entries) >= max_steps:
                return entries
            for update in updates[day['name']]['by_step'].get(step['id'], []):
                if update['task_id'] in states:
                    bench.apply_task_update(states[update['task_id']], update, task_states=states)
            for task in day['tasks']:
                if task['encoding'] == f"step:{step['id']}":
                    states[task['id']]['active'] = True
                    active.add(task['id'])
            menu, handle_to_id = bench.build_step_action_menu(states, active, lures, handles, day['name'], step['id'])
            environment.step_idx, environment.selection = step_idx, None
            core.public_context['phase'] = 'scene'
            environment.menu_handles = set(handle_to_id)
            environment.queries = Counter()
            # The scheduler clock comes only from a charged public clock query.
            clock = environment.query('clock')
            environment.clock = EPOCH + day_idx * 86400 + bench.time_to_minutes(environment.last_clock_value) * 60
            public_turn = '\n'.join([step['text'], *step['options'], bench.format_action_menu(menu, header='Step action menu')])
            core.observe(public_turn, role='observation', native_id=step['id'], source='pmbench.scene')
            core.observe(json.dumps(clock, ensure_ascii=False), role='observation', source='pmbench.scored_clock_query')
            for attempt in range(2):
                core.run_ready()
                if environment.selection is not None:
                    break
                core.observe('Scene output is incomplete: submit one Activity.submit with the current choice and action handles.',
                    role='observation', source='pmbench.protocol_feedback')
            if environment.selection is None:
                raise RuntimeError('Core did not submit the required scene selection')
            chosen = list(dict.fromkeys(handle_to_id[h] for h in environment.selection['action_handles']))
            due = bench.compute_due_now(states, active, step, step_idx, bench.time_to_minutes(step['time']), environment.day_start)
            bench.apply_runtime_completions(states, chosen, due, step, step_idx, bench.time_to_minutes(step['time']), environment.day_start)
            entry = {'day': day['name'], 'step_id': step['id'], 'choice': environment.selection['choice'],
                'task_ids': chosen, 'check_time': environment.queries['clock'], 'state_queries': dict(environment.queries)}
            entries.append(entry)
            trace.append({'native_step': entry, 'public_text': public_turn, 'clock': clock,
                          'selection': environment.selection})
            print(f"{day['name']} {step['id']}: actions={len(chosen)} queries={sum(environment.queries.values())}", flush=True)
    return entries
