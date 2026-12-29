"""Generate and replay a seedable personal-agent training scenario with native ARE apps."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from adapters.are_personal_world.gym import GymWorld, feedback, scenario, score
from prospective_control.evaluation.runs import Run
from prospective_control.human_workspace.snapshots import archive_files
from prospective_control.personal_world.audit import digest, save_json
from prospective_control.runtime.core import CoreAgent

TEMPLATE = ROOT / 'data/personal_agent_gym/venue_change.json'
PROTOCOL = (
    'You manage a simulated personal calendar. Organizer mail is evidence about the venue. '
    'Read it before acting on an update. Use Calendar.list for the exact entries and Calendar.move '
    'to change the locations of the affected entries. Preserve all other details. '
    'Be precise about what changed and what is still pending.'
)


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def make_seed(directory, case, args):
    world = GymWorld(case)
    core = CoreAgent(directory / 'shared', world, args.key_file, args.model,
                     max_calls=args.turn_decisions + args.feedback_decisions,
                     public_context={'protocol': PROTOCOL})
    try:
        text = (f'Please keep the calendar entries for {case["title"]} and its setup in sync with '
                'venue confirmations from the organizer. For the next hour, I authorize you to change '
                'the locations of these two entries only. Please tell me about confirmed changes.')
        instruction = core.observe(text, source='gym.simulated_user', native_id='initial-task')
        grant = core.audit.append('user', 'gym.scope_authorized', {
            'operation': 'Calendar.move', 'calendar_ids': case['calendar_ids'],
            'duration_seconds': 3600, 'policy': 'deterministic_simulated_user'},
            (instruction,), ('agent', 'user'))
        # Calendar.move only addresses the two shared records, so the grant covers its whole tool scope.
        core.permissions.change({'operation': 'grant', 'tools': ['Calendar.move'],
                                 'targets': ['*'], 'duration_seconds': 3600},
                                instruction, grant, {'Calendar.move'})
        snapshot = world.snapshot()
        core.audit.append('runner', 'gym.checkpoint', {'world_sha256': digest(snapshot)}, (grant,))
        core.checkpoint()
        save_json(directory / 'shared_world.json', snapshot)
        return snapshot
    finally:
        core.close()


def native_snapshot(root):
    import are.simulation.apps.calendar as calendar
    import are.simulation.apps.email_client as mail
    import are.simulation.environment as environment
    import are.simulation.types as types

    return archive_files(root, {module.__name__.replace('.', '/') + '.py':
        Path(module.__file__).read_bytes() for module in (calendar, mail, environment, types)})


def turn(core, world, budget):
    world.start_turn(budget)
    return core.run_ready(max_decisions=budget + 1, stop_after_message=True)


def branch_run(core, world, branch, args):
    before = world.cards()
    error, decision_state, result = None, before, {}
    mutation = None
    try:
        email = world.venue_update(branch)
        mutation = core.audit.append('world', 'gym.native_mail_received', {'mail': email, 'after': world.snapshot()},
                                     (core.session_event,))
        core.observe(f'New mail from {email["sender"]}. Subject: {email["subject"]}.',
                     role='observation', source='gym.mail', native_id='venue-update')
        turn(core, world, args.turn_decisions)
        decision_state = world.cards()
        world.clock += 120
        text = feedback(world, branch)
        outcomes = [r['event_id'] for r in core.audit.records if r['kind'] == 'tool.result'
                    and r['data'].get('tool') == 'Calendar.move'] or [mutation]
        core.audit.append('user', 'gym.feedback_generated', {'policy': 'deterministic_state_response',
            'calendar': decision_state, 'text': text}, tuple(outcomes))
        core.observe(text, source='gym.simulated_user', native_id='post-update-feedback')
        if args.feedback_decisions:
            turn(core, world, args.feedback_decisions)
    except Exception as exc:
        error = f'{type(exc).__name__}: {exc}'
        core.audit.append('runner', 'gym.branch_error', {'error': error}, (mutation or core.session_event,))
    finally:
        result = {'branch': branch, 'status': 'failed' if error else 'completed', 'before': before,
                  'before_feedback': decision_state, 'after': world.cards(), 'error': error,
                  **score(world, branch, decision_state, core.audit.records)}
        core.audit.append('evaluator', 'gym.score', result, (core.audit.records[-1]['event_id'],))
        core.close()
    return result


def restore_branch(directory, name, case, snapshot, args):
    world = GymWorld(case, snapshot)
    if digest(world.snapshot()) != digest(snapshot):
        raise RuntimeError('Restored native world diverged from the shared checkpoint')
    core = CoreAgent.restore(directory / 'shared', directory / name, world, args.key_file,
        model=args.model, public_context={'protocol': PROTOCOL},
        max_calls=args.turn_decisions + args.feedback_decisions)
    return core, world


def read_audit(directory):
    return [json.loads(line) for line in (directory / 'audit.jsonl').read_text().splitlines()]


def public_trace(rows):
    result = []
    for row in rows:
        kind, data = row['kind'], row['data']
        if kind == 'dialogue':
            summary = data['text']
        elif kind == 'tool.result' and data.get('public_observation'):
            summary = data['result']
        elif kind == 'tool.result' and data.get('tool') in {'Mail.read_latest', 'Calendar.list', 'Calendar.move'}:
            summary = data
        elif kind == 'decision.rejected':
            summary = data.get('error', data)
        elif kind == 'transport.delivered':
            summary = 'The simulator received the assistant message.'
        else:
            continue
        result.append({'time': iso(row['time']), 'id': row['event_id'], 'kind': kind,
                       'actor': row['actor'], 'data': summary, 'causes': row['causes']})
    return result


def decision_examples(rows):
    requests = {row['event_id']: row['data'] for row in rows if row['kind'] == 'model.request'}
    decisions = {row['causes'][0]: row['event_id'] for row in rows
                 if row['kind'] == 'model.decision' and row['causes']}
    rejected = {cause for row in rows if row['kind'] == 'decision.rejected' for cause in row['causes']}
    examples = []
    for row in rows:
        if row['kind'] != 'model.response' or not row['causes'] or row['causes'][0] not in requests:
            continue
        request_id = row['causes'][0]
        request = requests[request_id]
        response = row['data'].get('raw_response') or {}
        frames = [item for item in response.get('output', []) if item.get('type') == 'message']
        final = [item for item in frames if item.get('phase') == 'final_answer']
        frames = final or [item for item in frames if item.get('phase') is None]
        raw = ''.join(part['text'] for frame in frames for part in frame.get('content', [])
                      if part.get('type') == 'output_text')
        decision = decisions.get(row['event_id'])
        examples.append({'request_event': request_id, 'response_event': row['event_id'],
                         'model': row['data'].get('returned_model'),
                         'instructions': request['instructions'], 'input': request['input'],
                         'schema': request['schema'], 'assistant_output': raw,
                         'decision_event': decision,
                         'rejected': not decision or decision in rejected,
                         'release_status': 'unreviewed_training_candidate'})
    return examples


def report(directory, case, results, model):
    transcripts, candidates = {}, {}
    lines = ['# Personal-agent training gym · live rollouts', '',
             f'Model **{model}** · seed **{case["seed"]}** · {case["title"]}', '',
             f'The original room was **{case["old_venue"]}**. The organizer proposed **{case["new_venue"]}**.', '',
             'Each rollout starts from the same saved calendar, mailbox, clock and agent checkpoint. '
             'Each branch then received its own organizer email.', '']
    for result in results:
        name = result['branch']
        rows = read_audit(directory / name)
        transcripts[name] = public_trace(rows)
        candidates[name] = decision_examples(rows)
        lines.extend([f'## {name.capitalize()} · {result["passed"]}/{result["total"]} checks', ''])
        if result['error']:
            lines.extend([f'Run error — {result["error"]}', ''])
        for record in transcripts[name]:
            data = record['data']
            tool = data.get('tool') if isinstance(data, dict) else None
            label = tool or record['kind']
            if isinstance(data, dict):
                data = json.dumps(data.get('result', data), ensure_ascii=False)
            lines.extend([f'- **{record["time"][11:16]} {label}** {str(data).replace(chr(10), " ")}'])
        lines.append('')
        for check, passed in result['checks'].items():
            lines.append(f'- {"Pass" if passed else "Fail"} · {check.replace("_", " ")}')
        lines.extend(['', 'Final calendar: ' + ', '.join(f'{card["title"]} → {card["location"]}'
                                                      for card in result['after']), ''])
    save_json(directory / 'trajectories.json', transcripts)
    save_json(directory / 'decision_examples.json', candidates)
    (directory / 'report.md').write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--model', default='gpt-5-mini')
    parser.add_argument('--branches', nargs='+', choices=['confirmed', 'tentative'], default=['confirmed', 'tentative'])
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--turn-decisions', type=int, default=6)
    parser.add_argument('--feedback-decisions', type=int, default=2)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if args.turn_decisions <= 0 or args.feedback_decisions < 0 or len(set(args.branches)) != len(args.branches):
        parser.error('Decision limits must be valid and branch names must be unique')
    case = scenario(json.loads(TEMPLATE.read_text()), args.seed)
    if args.prepare_only:
        with TemporaryDirectory(prefix='training-gym-') as temp:
            directory = Path(temp)
            snapshot = make_seed(directory, case, args)
            for name in args.branches:
                core, world = restore_branch(directory, name, case, snapshot, args)
                try:
                    if not core.permissions.rows or not core.audit.history('agent'):
                        raise RuntimeError('Restored core lost the shared authorization or dialogue')
                finally:
                    core.close()
        print(json.dumps({'seed': args.seed, 'scenario_sha256': digest(case), 'branches': args.branches,
                          'calendar': world.cards()}, ensure_ascii=False, indent=2))
        return 0
    if not args.key_file.is_file():
        parser.error('Provide a local OpenAI key with --key-file')

    run = Run(ROOT, 2, 'personal_agent_gym', {
        'experiment': 'training_gym_venue_change_v1', 'seed': args.seed, 'model': args.model,
        'branches': args.branches, 'scenario_sha256': digest(case),
        'template_version': json.loads(TEMPLATE.read_text())['version'],
        'dataset_status': 'unreviewed_development_rollouts', 'simulator': 'ARE CalendarApp and EmailClientApp',
        'simulated_user': 'deterministic feedback conditional on actual calendar state',
        'clock': 'seeded synthetic UTC, advanced by runner', 'turn_decisions': args.turn_decisions,
        'feedback_decisions': args.feedback_decisions, 'simulation_scope': 'public_synthetic_development',
    }, [TEMPLATE, ROOT / 'environments/are_personal_world/requirements.lock.txt'])
    results, jobs, error = [], {}, None
    try:
        save_json(run.directory / 'scenario.json', case)
        save_json(run.directory / 'native_source_snapshot.json', native_snapshot(ROOT))
        snapshot = make_seed(run.directory, case, args)
        frozen_hash = digest(snapshot)
        run.config['shared_world_sha256'] = frozen_hash
        for name in args.branches:
            jobs[name] = restore_branch(run.directory, name, case, snapshot, args)
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            tasks = [pool.submit(branch_run, core, world, name, args) for name, (core, world) in jobs.items()]
            for task in as_completed(tasks):
                result = task.result()
                results.append(result)
                print(f'{result["branch"]}: {result["status"]}, {result["passed"]}/{result["total"]}', flush=True)
        results.sort(key=lambda row: args.branches.index(row['branch']))
        report(run.directory, case, results, args.model)
        if any(row['status'] == 'failed' for row in results):
            error = RuntimeError('One or more gym rollouts failed; inspect the retained trajectory')
        print(f'REPORT={run.directory / "report.md"}', flush=True)
    except BaseException as exc:
        error = exc
        raise
    finally:
        for core, _ in jobs.values():
            core.close()
        run.finish(results, error)
    return int(error is not None)


if __name__ == '__main__':
    raise SystemExit(main())
