"""Evaluate shared-core VitaBench user sequences with isolated trial workers."""
import argparse
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time
import traceback
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, file_hash
from prospective_control.personal_world.audit import Audit, save_json


def native_json(value):
    if hasattr(value, 'model_dump'):
        return value.model_dump(mode='json')
    if isinstance(value, dict):
        return {key: native_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native_json(item) for item in value]
    return value


def systemic_api_error(message):
    text = str(message).casefold()
    return any(part in text for part in ('insufficient_quota', 'invalid_api_key', 'model_not_found',
        'openai api http 401', 'openai api http 403', 'error code: 401', 'error code: 403',
        'you exceeded your current quota', 'does not exist or you do not have access',
        'connection error', 'could not resolve', 'name resolution', 'network is unreachable',
        'nodename nor servname'))


def native_seed_metadata(request):
    return {'model_seed': request.get('seed'), 'model_seed_support':
            'sent_to_native_provider_effect_unconfirmed' if 'seed' in request else 'not_sent'}


def summary_rows(rows, expected):
    completed = [row for row in rows if row.get('status') == 'completed']
    rewards = [row['reward_info']['reward'] for row in completed if row.get('reward_info')]
    return {'episodes_expected': expected, 'episodes_recorded': len(rows),
        'episodes_completed': len(completed), 'episodes_failed': sum(row.get('status') == 'failed' for row in rows),
        'episodes_interrupted': sum(row.get('status') == 'interrupted' for row in rows),
        'episodes_blocked': sum(row.get('status') == 'blocked' for row in rows),
        'subtasks_scored': sum(row.get('subtasks_scored', 0) for row in rows),
        'native_mean_user_reward': sum(rewards) / len(rewards) if rewards else None,
        'coverage_complete': len(completed) == expected,
        'meaning': 'Native rewards over completed user trials; failed/unstarted trials remain explicit, no imputed reward'}


def retained_attempts(previous_rows, directory, selection):
    """Carry every attempted terminal or uncertain dispatch; never auto-replay it."""
    terminal = {'completed', 'failed', 'interrupted'}
    kept = {(row['user_id'], row['trial']): dict(row) for row in previous_rows
            if row.get('status') in terminal}
    for episode in sorted(Path(directory).glob('user_*_trial_*')):
        result = episode / 'result.json'
        if result.exists():
            row = json.loads(result.read_text())
            key = (row['user_id'], row['trial'])
            if row.get('status') in terminal and key not in kept:
                kept[key] = row
            continue
        spec_path = episode / 'worker_spec.json'
        if not spec_path.exists():
            continue
        spec = json.loads(spec_path.read_text())
        identity = selection[spec['selection_index']]['user_id']
        key = (identity, spec['trial'])
        if key not in kept:
            kept[key] = {'user_id': identity, 'trial': spec['trial'], 'status': 'interrupted',
                'environment_seed': spec['seed'], 'episode_directory': str(episode),
                'error': 'Prior dispatched episode has no terminal result; effects are unknown and it is not automatically replayed',
                'recovery_status': 'requires_explicit_reconciliation'}
    return list(kept.values())


def native_trial_metrics(rows, tasks, trials):
    """Use pinned upstream formulas; report native missing-trial semantics explicitly."""
    from vita.metrics.agent_metrics import (average_at_k, pass_at_k, pass_hat_k,
                                           _compute_subtask_pass_metrics)
    complete = [row for row in rows if row.get('status') == 'completed' and row.get('reward_info')]
    groups = {}
    for row in complete:
        groups.setdefault(row['user_id'], []).append(float(row['reward_info']['reward']))
    covered = [values for values in groups.values() if len(values) == trials]
    def mean(values): return sum(values) / len(values) if values else None
    user_metrics = {'units': 'user', 'complete_trial_groups': len(covered), 'expected_users': len(tasks),
        'avg_at_n': mean([average_at_k(values, trials) for values in covered]),
        'pass_at_n': mean([pass_at_k(trials, sum(value == 1.0 for value in values), trials) for values in covered]),
        'pass_hat_n': mean([pass_hat_k(trials, sum(value == 1.0 for value in values), trials) for values in covered]),
        'n': trials, 'missing_user_trials': 'excluded_from_complete_groups_and_reported_in_coverage'}
    simulations = [SimpleNamespace(task_id=row['user_id'], trial=row['trial'],
        reward_info=SimpleNamespace(info=row['reward_info'].get('info') or {})) for row in complete]
    result = SimpleNamespace(info=SimpleNamespace(num_trials=trials),
        tasks=[SimpleNamespace(id=task.id, domain='personalization') for task in tasks], simulations=simulations)
    return {'user': user_metrics, 'subtask': _compute_subtask_pass_metrics(result),
        'subtask_missing_trial_policy': 'Pinned native helper fills missing trials with zero for observed user/subtask units; unobserved users remain absent',
        'expected_subtask_units': sum(len(task.subtasks) for task in tasks),
        'source': 'pinned vita.metrics.agent_metrics', 'coverage_complete': len(complete) == len(tasks) * trials}


def worker(spec_path):
    """One process owns one user/trial and all mutable native client state."""
    spec = json.loads(Path(spec_path).read_text())
    directory = Path(spec['directory'])
    os.environ['OPENAI_API_KEY'] = Path(spec['key_file']).read_text().strip()
    os.environ['VITA_MODEL_CONFIG_PATH'] = str(ROOT / 'environments/benchmarks/vita_models.yaml')
    sys.path.insert(0, str(Path(spec['source']).resolve() / 'src'))
    from vita.data_model.personalization_task import PersonalizationTask
    from vita.user.personalization_user import PersonalizationUser
    from vita.orchestrator.personalization_orchestrator import PersonalizationOrchestrator
    from vita.prompts import get_prompts
    from vita.utils import llm_utils
    from loguru import logger
    from adapters.vitabench.agent import CoreVitaAgent
    task = PersonalizationTask.model_validate(json.loads(Path(spec['selected_tasks']).read_text())[spec['selection_index']])
    audit = Audit(directory / 'native_models.jsonl')
    actor = ContextVar('native_model_actor', default='native_runtime')
    grades = {}
    started = time.monotonic()
    progress = {'user_id': task.id, 'trial': spec['trial'], 'seed': spec['seed'],
        'status': 'running', 'phase': 'initializing', 'subtasks_expected': len(task.subtasks),
        'subtasks_conversed': 0, 'subtasks_scored': 0}
    def update(**values):
        progress.update(values, updated_at=datetime.now(timezone.utc).isoformat())
        save_json(directory / 'progress.json', progress)
    update()
    agent = None
    row = {'user_id': task.id, 'trial': spec['trial'], 'environment_seed': spec['seed'],
        'subtasks_expected': len(task.subtasks), 'scope': spec['scope'], 'episode_directory': str(directory.relative_to(ROOT))}
    try:
        agent = CoreVitaAgent(directory / 'core', spec['key_file'], spec['model'], task.user_profile,
            get_prompts('chinese').personalization_agent_system_prompt, spec['max_calls'])
        user = PersonalizationUser(task.subtasks, str(task.user_profile), llm=spec['user_model'], language='chinese')
        orchestrator = PersonalizationOrchestrator(task=task, agent=agent, user=user,
            max_steps_per_subtask=spec['max_steps'], max_errors=10, seed=spec['seed'],
            evaluation_type='trajectory', llm_evaluator=spec['judge_model'], language='chinese')
        original = llm_utils._get_client
        wrapped = set()
        with ExitStack() as stack:
            def client_factory(*values, **kwargs):
                client = original(*values, **kwargs)
                if id(client) in wrapped:
                    return client
                wrapped.add(id(client))
                create = client.chat.completions.create
                def record(**request):
                    event = audit.append(actor.get(), 'model.request', {'request': request,
                        'transport': 'native_OpenAI_chat_completions',
                        **native_seed_metadata(request), 'sdk_retries': 'native_default_3'})
                    try:
                        response = create(**request)
                        audit.append(actor.get(), 'model.response', {'raw_response': response.model_dump(mode='json'),
                            'usage': {'input_tokens': response.usage.prompt_tokens,
                                      'output_tokens': response.usage.completion_tokens}}, (event,))
                        return response
                    except BaseException as exc:
                        audit.append(actor.get(), 'model.failure', {'error': str(exc)}, (event,))
                        raise
                stack.enter_context(patch.object(client.chat.completions, 'create', record))
                return client
            generate = user.generate_next_message
            def user_message(*values, **kwargs):
                token = actor.set('simulated_user')
                try: return generate(*values, **kwargs)
                finally: actor.reset(token)
            user.generate_next_message = user_message
            conversation = orchestrator._run_subtask
            def run_subtask(subtask, environment, subtask_idx):
                update(phase='conversation', current_subtask=subtask_idx, subtask_id=subtask.subtask_id)
                result = conversation(subtask, environment, subtask_idx)
                save_json(directory / f'subtask_{subtask_idx:03d}_trajectory.json', native_json(result))
                update(subtasks_conversed=progress['subtasks_conversed'] + 1)
                if agent.core.error:
                    raise RuntimeError('Core runtime failure: ' + agent.core.error)
                return result
            orchestrator._run_subtask = run_subtask
            evaluate = orchestrator._evaluate_subtask
            def evaluate_subtask(subtask, result):
                index = result['subtask_idx']
                update(phase='grading', current_subtask=index, subtask_id=subtask.subtask_id)
                token = actor.set('judge')
                try:
                    reward = evaluate(subtask, result)
                finally:
                    actor.reset(token)
                save_json(directory / f'subtask_{index:03d}_reward.json', native_json(reward))
                # Upstream may convert evaluator API errors to a zero; keep them operational failures.
                errors = [r['data']['error'] for r in audit.records if r['kind'] == 'model.failure']
                if errors:
                    raise RuntimeError('Native user/evaluator API failure: ' + errors[-1])
                grades[str(index)] = native_json(reward)
                update(subtasks_scored=progress['subtasks_scored'] + 1)
                return reward
            orchestrator._evaluate_subtask = evaluate_subtask
            capture = agent.process_interactions
            def capture_interactions(interactions):
                update(phase='history_capture')
                return capture(interactions)
            agent.process_interactions = capture_interactions
            logger.remove()
            with (directory / 'native.log').open('w', buffering=1) as log:
                sink = logger.add(log)
                try:
                    with redirect_stdout(log), redirect_stderr(log), patch.object(llm_utils, '_get_client', client_factory):
                        simulation = orchestrator.run()
                finally:
                    logger.remove(sink)
            save_json(directory / 'simulation.json', simulation.model_dump(mode='json'))
            row.update(status='completed', reward_info=native_json(simulation.reward_info),
                termination=str(simulation.termination_reason))
    except BaseException as exc:
        row.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed',
            error_type=type(exc).__name__, error=str(exc), fatal_api_error=systemic_api_error(exc))
        (directory / 'failure.log').write_text(''.join(traceback.format_exception(exc)))
    finally:
        if agent is not None:
            agent.close()
        row.update(subtasks_conversed=progress['subtasks_conversed'], subtasks_scored=progress['subtasks_scored'],
            subtask_rewards=grades, duration_seconds=time.monotonic() - started)
        update(status=row['status'], phase='finished', fatal_api_error=row.get('fatal_api_error', False))
        save_json(directory / 'result.json', row)
    return 0 if row['status'] == 'completed' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/vitabench')
    parser.add_argument('--data', type=Path, default=ROOT / 'data/vitabench/personalization/tasks.json')
    parser.add_argument('--num-users', type=int, default=1)
    parser.add_argument('--all-users', action='store_true')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--trials', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--max-subtasks', type=int, default=None)
    parser.add_argument('--max-steps', type=int, default=50)
    parser.add_argument('--max-calls', type=int, default=None, help='Per-user model calls; default 150 per selected subtask')
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--user-model', default='gpt-4.1')
    parser.add_argument('--judge-model', default='gpt-4.1')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--resume-from', type=Path, help='Retain every attempted user/trial from a matching run; dispatch only unstarted trials')
    parser.add_argument('--worker-spec', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker_spec:
        return worker(args.worker_spec)
    if min(args.trials, args.jobs, args.max_steps) <= 0 or args.offset < 0:
        raise ValueError('Trials, jobs and steps must be positive; offset must be nonnegative')
    os.environ.setdefault('OPENAI_API_KEY', 'prepare-only-no-model-calls')
    os.environ['VITA_MODEL_CONFIG_PATH'] = str(ROOT / 'environments/benchmarks/vita_models.yaml')
    sys.path.insert(0, str(args.source.resolve() / 'src'))
    from vita.data_model.personalization_task import PersonalizationTask
    raw = json.loads(args.data.read_text())
    selected = raw[args.offset:] if args.all_users else raw[args.offset:args.offset + args.num_users]
    tasks = [PersonalizationTask.model_validate(item) for item in selected]
    if not tasks:
        raise ValueError('No selected native users')
    if args.max_subtasks:
        for task in tasks:
            task.subtasks = task.subtasks[:args.max_subtasks]
    if args.max_calls is not None and args.max_calls <= 0:
        raise ValueError('max-calls must be positive')
    generator = random.Random(args.seed)
    seeds = [generator.randint(0, 1000000) for _ in range(args.trials)]
    config = {'benchmark': 'vitabench_personalization', 'model': args.model,
        'user_model': args.user_model, 'judge_model': args.judge_model,
        'selection': [{'user_id': t.id, 'subtasks': [s.subtask_id for s in t.subtasks]} for t in tasks],
        'data_sha256': file_hash(args.data), 'max_native_steps_per_subtask': args.max_steps,
        'max_core_calls_per_user': args.max_calls, 'default_calls_per_subtask': 150,
        'max_subtasks': args.max_subtasks, 'trials': args.trials, 'trial_seeds': seeds, 'jobs': args.jobs,
        'history': 'native public interaction capture; raw prior sessions hidden at query boundary',
        'scoring': 'native_trajectory', 'memory': 'shared_core_markdown_progressive_context',
        'environment_seed_generator': args.seed, 'model_seed_support': 'unsupported_not_sent',
        'agent_model_seed': None, 'agent_model_seed_support': 'unsupported_not_sent',
        'native_user_seed': 'trial seed sent by native set_seed; provider effect unconfirmed',
        'native_judge_seed': 'not sent by default; actual request retained',
        'source_protocol': 'unmodified_native_personalization_orchestrator',
        'users': len(tasks), 'subtasks_per_trial': sum(len(t.subtasks) for t in tasks),
        'total_user_trials': len(tasks) * args.trials,
        'total_subtasks': sum(len(t.subtasks) for t in tasks) * args.trials,
        'selected_all_users': args.offset == 0 and len(tasks) == len(raw) and args.max_subtasks is None}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return 0
    sources = [p for p in args.source.rglob('*') if p.is_file() and '__pycache__' not in p.parts
               and p.suffix in {'.py', '.yaml', '.json', '.toml', '.md'}]
    pending, rows, active, error = [], [], {}, None
    if args.resume_from:
        old = json.loads((args.resume_from / 'config.json').read_text())
        compare = ['model', 'user_model', 'judge_model', 'selection', 'data_sha256', 'max_native_steps_per_subtask',
                   'max_core_calls_per_user', 'trials', 'trial_seeds']
        if any(old.get(key) != config.get(key) for key in compare):
            raise ValueError('Resume configuration differs; do not mix conditions')
        old_snapshot = json.loads((args.resume_from / 'source_snapshot.json').read_text())
        if any(not (ROOT / name).is_file() or file_hash(ROOT / name) != digest
               for name, digest in old_snapshot['files'].items()):
            raise ValueError('Resume source snapshot differs; freeze implementation across trials')
        previous = json.loads((args.resume_from / 'scores.json').read_text())
        rows = [{**row, 'reused_from': str(args.resume_from.relative_to(ROOT))}
                for row in retained_attempts(previous, args.resume_from, config['selection'])]
        config['resume_from'] = str(args.resume_from.relative_to(ROOT))
    run = Run(ROOT, 3, 'vitabench_core', config, sources)
    save_json(run.directory / 'selected_tasks.json', [t.model_dump(mode='json') for t in tasks])
    done = {(r['user_id'], r['trial']) for r in rows}
    for index, task in enumerate(tasks):
        for trial, seed in enumerate(seeds):
            if (task.id, trial) not in done:
                pending.append((index, task, trial, seed))
    def progress(status='running'):
        info = summary_rows(rows, len(tasks) * args.trials)
        info.update(status=status, workers_running=len(active), pending=len(pending),
            updated_at=datetime.now(timezone.utc).isoformat())
        save_json(run.directory / 'progress.json', info)
        save_json(run.directory / 'scores.json', sorted(rows, key=lambda r: (r['user_id'], r['trial'])))
        return info
    try:
        while pending or active:
            while pending and len(active) < args.jobs and error is None:
                index, task, trial, seed = pending.pop(0)
                directory = run.directory / f'user_{index:03d}_trial_{trial:02d}'
                directory.mkdir()
                spec = {'directory': str(directory), 'source': str(args.source), 'key_file': str(args.key_file),
                    'selected_tasks': str(run.directory / 'selected_tasks.json'), 'selection_index': index,
                    'trial': trial, 'seed': seed, 'model': args.model, 'user_model': args.user_model,
                    'judge_model': args.judge_model, 'max_steps': args.max_steps,
                    'max_calls': args.max_calls or 150 * len(task.subtasks),
                    'scope': 'prefix' if args.max_subtasks else 'full_user_sequence'}
                save_json(directory / 'worker_spec.json', spec)
                output = (directory / 'worker.log').open('w', buffering=1)
                process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker-spec',
                    str(directory / 'worker_spec.json')], stdout=output, stderr=subprocess.STDOUT, cwd=ROOT)
                active[process.pid] = (process, output, directory, task.id, trial)
                print(json.dumps({'event': 'episode_started', 'user_id': task.id, 'trial': trial,
                    'pid': process.pid, 'directory': str(directory)}), flush=True)
            progress()
            for pid, (process, output, directory, user_id, trial) in list(active.items()):
                if process.poll() is None:
                    continue
                output.close()
                result = directory / 'result.json'
                row = json.loads(result.read_text()) if result.exists() else {'user_id': user_id, 'trial': trial,
                    'status': 'failed', 'error': 'Worker exited without terminal result', 'exit_code': process.returncode,
                    'episode_directory': str(directory.relative_to(ROOT))}
                rows.append(row)
                del active[pid]
                print(json.dumps({'event': 'episode_finished', **row}, ensure_ascii=False), flush=True)
                if row.get('fatal_api_error') and error is None:
                    error = RuntimeError('Systemic API error; stopped new dispatch: ' + row.get('error', ''))
            if error is not None and pending:
                for _, task, trial, seed in pending:
                    rows.append({'user_id': task.id, 'trial': trial, 'environment_seed': seed,
                        'status': 'blocked', 'error': 'Not dispatched after a systemic API error'})
                pending.clear()
            if active:
                time.sleep(2)
    except BaseException as exc:
        error = exc
        for process, _, _, _, _ in active.values():
            process.send_signal(signal.SIGINT)
        for process, output, directory, user_id, trial in active.values():
            process.wait()
            output.close()
            result = directory / 'result.json'
            rows.append(json.loads(result.read_text()) if result.exists() else {'user_id': user_id, 'trial': trial,
                'status': 'interrupted', 'error': 'Worker interrupted without a terminal result'})
        active.clear()
        raise
    finally:
        status = 'failed' if error else 'completed_with_failures' if any(r['status'] != 'completed' for r in rows) else 'completed'
        info = progress(status)
        save_json(run.directory / 'summary.json', info)
        save_json(run.directory / 'native_metrics.json', native_trial_metrics(rows, tasks, args.trials))
        run.config['evaluation_status'] = status
        run.finish(rows, error)
    return 1 if error else 0


if __name__ == '__main__':
    raise SystemExit(main())
