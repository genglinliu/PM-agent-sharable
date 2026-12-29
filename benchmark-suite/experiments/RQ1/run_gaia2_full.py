"""Run the fixed full Gaia2 validation protocol with isolated native episodes."""
import argparse
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import inspect
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, file_hash
from prospective_control.personal_world.audit import Audit, save_json
from prospective_control.artifacts import seal_run

CAPABILITIES = ('execution', 'search', 'adaptability', 'time', 'ambiguity')
MANIFEST = ROOT / 'environments/benchmarks/gaia2_full_data.json'


def build_plan(manifest, *, root=ROOT):
    """Read public row identities; scenario bodies remain runner-side evidence."""
    import pyarrow.parquet as pq
    datasets = {row['category']: row for row in manifest['files']}
    mini = json.loads((root / 'environments/benchmarks/gaia2_data.json').read_text())['files'][0]
    phases = [("standard", category, datasets[category]) for category in CAPABILITIES]
    phases += [(phase, 'mini', mini) for phase in ('agent2agent', 'noise')]
    jobs = []
    for phase, partition, file in phases:
        path = root / file['path']
        if not path.is_file() or file_hash(path) != file['sha256']:
            raise ValueError('Missing or changed pinned Gaia2 input: ' + str(path))
        columns = ['id', 'scenario_id'] + (['category'] if partition == 'mini' else [])
        rows = pq.read_table(path, columns=columns).to_pylist()
        if len(rows) != 160:
            raise ValueError('Full Gaia2 partition requires all 160 rows: ' + partition)
        for index, row in enumerate(rows):
            for repetition in range(1, 4):
                jobs.append({'episode_id': f'{phase}_{partition}_{index:03d}_r{repetition}',
                    'phase': phase, 'partition': partition, 'category': row.get('category', partition),
                    'row_index': index, 'record_id': row['id'], 'scenario_id': row['scenario_id'],
                    'run_number': repetition, 'data_path': file['path'], 'data_sha256': file['sha256']})
    return jobs


def systemic_error(text):
    value = text.casefold()
    return any(token in value for token in ('insufficient_quota', 'invalid_api_key', 'authenticationerror',
        'http 401', 'http 403', 'permission_denied', 'model_not_found', 'does not exist or you do not have access',
        'could not resolve', 'nodename nor servname', 'name or service not known', 'temporary failure in name resolution',
        'context budget', 'urlopen error', 'network is unreachable'))


def batch_jobs(plan, existing, limit=0, interleave=False):
    pending = [job for job in plan if job['episode_id'] not in existing]
    if interleave:
        groups = {}
        for job in pending:
            groups.setdefault((job['phase'], job['partition']), deque()).append(job)
        pending = []
        while any(groups.values()):
            for group in groups.values():
                if group:
                    pending.append(group.popleft())
    return pending[:limit] if limit else pending


def native_config(job, directory):
    """Match the fixed upstream full-submission phase configurations."""
    from are.simulation.scenarios.config import ScenarioRunnerConfig
    from are.simulation.agents.are_simulation_agent_config import LLMEngineConfig
    from are.simulation.scenarios.utils.scenario_expander import EnvEventsConfig
    from are.simulation.types import ToolAugmentationConfig
    return ScenarioRunnerConfig(agent='default', model=job['model'], model_provider='openai', oracle=False,
        export=True, output_dir=str(directory / 'native'), trace_dump_format='both', max_turns=None,
        simulated_generation_time_mode='fixed',
        a2a_app_prop=1.0 if job['phase'] == 'agent2agent' else 0.0,
        a2a_app_agent='default_app_agent', a2a_model=job['auxiliary_model'], a2a_model_provider='openai',
        judge_engine_config=LLMEngineConfig(model_name=job['judge_model'], provider='openai'),
        tool_augmentation_config=ToolAugmentationConfig() if job['phase'] == 'noise' else None,
        env_events_config=EnvEventsConfig(num_env_events_per_minute=10, env_events_seed=0) if job['phase'] == 'noise' else None)


def usage(directory):
    totals = {'attempts': 0, 'calls': 0, 'input_tokens': 0, 'output_tokens': 0}
    errors = []
    for path in directory.rglob('*.jsonl'):
        lines = path.read_text().splitlines(keepends=True)
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                if index == len(lines) - 1 and not line.endswith('\n'):
                    errors.append('Interrupted audit tail preserved: ' + str(path))
                    continue
                raise
            if row.get('kind') == 'model.request':
                totals['attempts'] += 1
            elif row.get('kind') == 'model.response':
                totals['calls'] += 1
                for key in ('input_tokens', 'output_tokens'):
                    totals[key] += row['data'].get('usage', {}).get(key, 0)
            elif row.get('kind') == 'model.failure':
                errors.append(row['data'].get('error', ''))
    return totals, errors


def episode(job_path):
    """One subprocess owns all native state, model hooks and environment threads."""
    job = json.loads(job_path.read_text())
    directory = job_path.parent
    save_json(directory / 'status.json', {'status': 'running', 'episode_id': job['episode_id'], 'pid': os.getpid()})
    row = {key: job[key] for key in ('episode_id', 'phase', 'partition', 'category', 'record_id', 'scenario_id', 'run_number')}
    row.update(status='runtime_error', success=False, exception=None)
    started = time.monotonic()
    completion, native_module = None, None
    try:
        os.environ['OPENAI_API_KEY'] = Path(job['key_file']).read_text().strip()
        os.environ['DEMO_FS_PATH'] = str(Path(job['filesystem']).resolve())
        import pyarrow.parquet as pq
        from are.simulation.scenario_runner import ScenarioRunner
        from are.simulation.benchmark.scenario_loader import load_scenario
        from are.simulation.scenarios.scenario_imported_from_json.utils import preprocess_scenario_from_config
        from are.simulation.agents.llm.litellm import litellm_engine
        from adapters.gaia2.agent import CoreBuilder
        table = pq.read_table(ROOT / job['data_path'], columns=['id', 'scenario_id', 'data'])
        record = table.slice(job['row_index'], 1).to_pylist()[0]
        del table
        if record['id'] != job['record_id'] or record['scenario_id'] != job['scenario_id']:
            raise ValueError('Pinned scenario row identity changed')
        row['scenario_sha256'] = hashlib.sha256(record['data'].encode()).hexdigest()
        audit = Audit(directory / 'native_models.jsonl')
        native_module, completion = litellm_engine, litellm_engine.completion
        def recorded_completion(**request):
            stack = [{'module': frame.frame.f_globals.get('__name__', ''), 'function': frame.function}
                     for frame in inspect.stack()[1:9]]
            actor = ('app_agent' if any('app_agent' in item['module'] for item in stack) else
                     'judge' if any('.validation' in item['module'] for item in stack) else 'native_auxiliary')
            event = audit.append(actor, 'model.request', {'request': {k: v for k, v in request.items() if k != 'api_key'},
                'caller_stack': stack, 'model_seed': None, 'model_seed_support': 'unsupported_not_sent'})
            try:
                result = completion(**request)
                audit.append(actor, 'model.response', {'raw_response': result.model_dump(mode='json'),
                    'usage': {'input_tokens': result.usage.prompt_tokens, 'output_tokens': result.usage.completion_tokens}}, (event,))
                return result
            except BaseException as exc:
                audit.append(actor, 'model.failure', {'error': str(exc)}, (event,))
                raise
        litellm_engine.completion = recorded_completion
        with (directory / 'native.log').open('w') as log, redirect_stdout(log), redirect_stderr(log):
            scenario, _ = load_scenario(record['data'], record['scenario_id'], load_completed_events=False)
            if scenario is None:
                raise RuntimeError('Native scenario import failed')
            scenario.run_number = job['run_number']
            row['environment_seed'] = scenario.seed
            config = native_config(job, directory)
            save_json(directory / 'native_config.json', config.model_dump(mode='json'))
            preprocess_scenario_from_config(scenario, config)
            builder = CoreBuilder(directory / 'core', job['model'], Path(job['key_file']), job['max_calls'],
                                  job['context_budget_tokens'])
            result = ScenarioRunner(agent_builder=builder).run(config, scenario)
            row.update(status='runtime_error' if result.exception else 'completed', success=bool(result.success),
                exception=str(result.exception) if result.exception else None, validation=str(result),
                native_export_path=result.export_path)
    except BaseException as exc:
        row.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'runtime_error', exception=str(exc))
        (directory / 'failure.log').write_text(traceback.format_exc())
    finally:
        if native_module is not None:
            native_module.completion = completion
        totals, failures = usage(directory)
        row.update(duration_seconds=time.monotonic() - started, usage=totals,
                   systemic_failure=any(systemic_error(message) for message in [row['exception'] or '', *failures]))
        save_json(directory / 'result.json', row)
        save_json(directory / 'status.json', {'status': row['status'], 'episode_id': row['episode_id']})
        seal_run(ROOT, directory, extra_keep=[str(p.relative_to(ROOT)) for p in directory.glob('*.json')])
    return row


def execute_job(job_path, timeout):
    directory = job_path.parent
    with (directory.parent.parent / 'logs' / (directory.name + '.log')).open('w') as log:
        process = subprocess.Popen([sys.executable, __file__, '--episode-job', str(job_path)],
                                   cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            code = -signal.SIGKILL
    result = directory / 'result.json'
    if result.exists():
        row = json.loads(result.read_text())
        if code == -signal.SIGKILL:
            row['wall_timeout'] = True
        return row
    job = json.loads(job_path.read_text())
    row = {key: job[key] for key in ('episode_id', 'phase', 'partition', 'category', 'record_id', 'scenario_id', 'run_number')}
    totals, failures = usage(directory)
    row.update(status='timeout' if code == -signal.SIGKILL else 'runtime_error', success=False,
        exception='Episode process exited without a terminal result; retained raw evidence requires inspection',
        exit_code=code, usage=totals, systemic_failure=any(systemic_error(message) for message in failures))
    save_json(result, row)
    save_json(directory / 'status.json', {'status': row['status'], 'episode_id': row['episode_id']})
    seal_run(ROOT, directory, extra_keep=[str(p.relative_to(ROOT)) for p in directory.glob('*.json')])
    return row


def progress(directory, plan, rows, active, status):
    ordered = sorted(rows, key=lambda r: r['episode_id'])
    groups = {}
    for row in ordered:
        group = groups.setdefault(row['phase'] + '/' + row['category'], {'attempted': 0, 'successes': 0, 'runtime_errors': 0})
        group['attempted'] += 1
        group['successes'] += row['success']
        group['runtime_errors'] += row['status'] != 'completed'
    value = {'status': status, 'total': len(plan), 'finished': len(ordered), 'remaining': len(plan)-len(ordered),
        'active': active, 'successes': sum(r['success'] for r in ordered), 'by_phase_category': groups,
        'updated_at_unix': time.time()}
    save_json(directory / 'scores.json', ordered)
    save_json(directory / 'progress.json', value)
    print(json.dumps(value), flush=True)


def previous_rows(sources, config, plan):
    """Reuse terminal attempts; ambiguous prior starts are retained as unresolved."""
    rows, seen = [], set()
    expected = {job['episode_id']: job for job in plan}
    for source in sources:
        prior = json.loads((source / 'config.json').read_text())
        for field in ('model', 'judge_model', 'auxiliary_model', 'max_core_calls_per_scenario', 'dataset_revision',
                      'core_source_hashes', 'native_source_hashes', 'filesystem_manifest_sha256', 'context_budget_tokens'):
            if prior.get(field) != config[field]:
                raise ValueError('Resume cannot change the frozen evaluation condition: ' + field)
        candidates = json.loads((source / 'scores.json').read_text())
        for directory in sorted((source / 'episodes').glob('*')):
            if not directory.is_dir() or directory.name in {row['episode_id'] for row in candidates}:
                continue
            if (directory / 'result.json').exists():
                candidates.append(json.loads((directory / 'result.json').read_text()))
            elif ((directory / 'job.json').exists() or (directory / 'status.json').exists()
                  or any(directory.rglob('*.jsonl'))):
                item = expected[directory.name]
                totals, _ = usage(directory)
                candidates.append({**item, 'status': 'unresolved_previous_attempt', 'success': False, 'usage': totals,
                    'exception': 'Prior episode started without a terminal result; preserved, never replayed automatically'})
        for row in candidates:
            if row['episode_id'] not in expected:
                raise ValueError('Resume contains an episode outside this fixed plan')
            if row['episode_id'] not in seen:
                rows.append({**row, 'inherited_from': str(source)})
                seen.add(row['episode_id'])
    return rows, seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--episode-job', type=Path)
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--episode-timeout', type=int, default=1860)
    parser.add_argument('--max-calls', type=int, default=150)
    parser.add_argument('--context-budget-tokens', type=int, default=96000)
    parser.add_argument('--max-new-episodes', type=int, default=0, help='Bound this batch; 0 runs all remaining episodes')
    parser.add_argument('--interleave-partitions', action='store_true', help='Round-robin over five standard splits, A2A and noise')
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--judge-model', default='gpt-4.1')
    parser.add_argument('--auxiliary-model', default='gpt-4.1')
    parser.add_argument('--filesystem', type=Path, default=ROOT / 'data/gaia2/filesystem/demo_filesystem')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--resume-from', type=Path, action='append', default=[])
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if args.episode_job:
        return episode(args.episode_job)
    if args.workers < 1 or args.episode_timeout < 1 or args.context_budget_tokens < 1 or args.max_new_episodes < 0:
        raise ValueError('Workers and episode timeout must be positive')
    manifest = json.loads(MANIFEST.read_text())
    plan = build_plan(manifest)
    import are.simulation
    native_root = Path(are.simulation.__file__).parent
    config = {'benchmark': 'gaia2_full_validation', 'model': args.model, 'judge_model': args.judge_model,
        'auxiliary_model': args.auxiliary_model, 'auxiliary_agent': 'default_app_agent',
        'scope': 'official_standard_800_a2a_160_noise_160_each_three_runs', 'episodes': len(plan),
        'phase_counts': dict(Counter(item['phase'] for item in plan)), 'dataset_revision': manifest['dataset_revision'],
        'data_files': manifest['files'] + json.loads((ROOT / 'environments/benchmarks/gaia2_data.json').read_text())['files'],
        'filesystem_manifest_sha256': file_hash(ROOT / 'environments/benchmarks/gaia2_filesystem_data.json'),
        'max_core_calls_per_scenario': args.max_calls, 'generation_time': 'native fixed offset per internal model call',
        'workers': args.workers, 'episode_wall_timeout_seconds': args.episode_timeout,
        'context_budget_tokens': args.context_budget_tokens, 'max_new_episodes': args.max_new_episodes,
        'interleave_partitions': args.interleave_partitions,
        'environment_seeds': 'native scenario.seed; noise env_events_seed=0', 'model_seed_support': 'unsupported_not_sent',
        'resume_from': [str(p) for p in args.resume_from], 'retry_policy': 'never rerun a recorded episode automatically',
        'native_source_hashes': {str(p.relative_to(native_root)): file_hash(p) for p in native_root.rglob('*.py')
            if '__pycache__' not in p.parts},
        'oracle': False, 'core_source_hashes': {str(p.relative_to(ROOT)): file_hash(p)
            for folder in ('src/prospective_control', 'adapters/gaia2') for p in (ROOT / folder).rglob('*.py')
            if '__pycache__' not in p.parts}}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    rows, existing = previous_rows(args.resume_from, config, plan)
    native_sources = [p for p in (ROOT / '.cache/benchmarks/nine/gaia2').rglob('*.py') if '__pycache__' not in p.parts]
    inputs = [ROOT / row['path'] for row in config['data_files']]
    run = Run(ROOT, 1, 'gaia2_full', config, [*native_sources, *inputs])
    from prospective_control.human_workspace.snapshots import archive_files
    save_json(run.directory / 'native_source_snapshot.json', archive_files(ROOT, {
        'are/simulation/' + str(p.relative_to(native_root)): p.read_bytes() for p in native_root.rglob('*.py') if '__pycache__' not in p.parts}))
    save_json(run.directory / 'native_filesystem_snapshot.json', archive_files(ROOT, {
        str(p.relative_to(ROOT)): p.read_bytes() for p in args.filesystem.rglob('*') if p.is_file()}))
    save_json(run.directory / 'plan.json', plan)
    (run.directory / 'episodes').mkdir()
    (run.directory / 'logs').mkdir()
    batch = batch_jobs(plan, existing, args.max_new_episodes, args.interleave_partitions)
    save_json(run.directory / 'batch_plan.json', batch)
    pending = iter(batch)
    active, blocked, error = {}, False, None
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            def dispatch():
                item = next(pending, None)
                if item is None:
                    return False
                directory = run.directory / 'episodes' / item['episode_id']
                directory.mkdir()
                job = {**item, 'model': args.model, 'judge_model': args.judge_model, 'auxiliary_model': args.auxiliary_model,
                    'max_calls': args.max_calls, 'context_budget_tokens': args.context_budget_tokens,
                    'key_file': str(args.key_file.resolve()), 'filesystem': str(args.filesystem.resolve())}
                save_json(directory / 'job.json', job)
                future = pool.submit(execute_job, directory / 'job.json', args.episode_timeout)
                active[future] = item['episode_id']
                return True
            for _ in range(args.workers):
                dispatch()
            progress(run.directory, plan, rows, list(active.values()), 'running')
            while active:
                done, _ = wait(active, timeout=30, return_when=FIRST_COMPLETED)
                for future in done:
                    identity = active.pop(future)
                    row = future.result()
                    rows.append(row)
                    blocked |= row.get('systemic_failure', False)
                    if not blocked:
                        dispatch()
                progress(run.directory, plan, rows, list(active.values()), 'systemic_failure_draining' if blocked else 'running')
            if blocked:
                raise RuntimeError('Systemic API/network failure; stopped dispatching new episodes and retained all attempted evidence')
            if len(rows) != len(existing) + len(batch):
                raise RuntimeError('Full evaluation ended with incomplete coverage')
    except BaseException as exc:
        error = exc
        raise
    finally:
        totals = {key: sum(row.get('usage', {}).get(key, 0) for row in rows)
                  for key in ('attempts', 'calls', 'input_tokens', 'output_tokens')}
        totals.update(cost_usd=None, cost_status='provider_price_unknown')
        current_totals = {key: sum(row.get('usage', {}).get(key, 0) for row in rows if not row.get('inherited_from'))
                          for key in ('attempts', 'calls', 'input_tokens', 'output_tokens')}
        run.config.update(usage=totals, current_run_usage=current_totals,
            usage_scope='aggregate of persisted episode counters; inherited episodes identified separately',
            runtime_error_count=sum(row['status'] != 'completed' for row in rows),
            status='interrupted' if isinstance(error, KeyboardInterrupt) else 'failed' if error else
                   'batch_completed' if len(rows) < len(plan) else 'completed',
            evaluation_complete=len(rows) == len(plan), batch_episodes=len(batch),
            duration_seconds=time.monotonic() - run.started)
        if error is not None:
            run.config.update(error_type=type(error).__name__, error=str(error))
            (run.directory / 'failure.log').write_text(''.join(traceback.format_exception(error)))
        progress(run.directory, plan, rows, list(active.values()), run.config['status'])
        # Child audit files have already been sealed. Count their persisted
        # actual usage once, before sealing the parent evidence and summaries.
        save_json(run.directory / 'usage.json', totals)
        save_json(run.directory / 'config.json', run.config)
        seal_run(ROOT, run.directory, extra_keep=[str(p.relative_to(ROOT)) for p in run.directory.glob('*.json')])


if __name__ == '__main__':
    main()
