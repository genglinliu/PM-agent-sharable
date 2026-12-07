"""Run the shared agent on native HALO checkpoints and score newly generated actions."""
import argparse
import ast
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import tarfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, RecordedClient, file_hash
from prospective_control.personal_world.audit import save_json
from prospective_control.runtime.core import CoreAgent


def fatal_api_error(message):
    """Stop admission for known account/model failures, without retrying calls."""
    text = message.casefold()
    return any(marker in text for marker in (
        'invalid_api_key', 'insufficient_quota', 'model_not_found',
        'billing_hard_limit', 'account_deactivated', 'authenticationerror',
        'http 401', 'http 403', 'permissiondeniederror', 'frozen source mismatch',
        'could not resolve', 'nodename nor servname', 'name or service not known',
        'temporary failure in name resolution', 'network is unreachable', 'urlopen error'))



def runtime_fingerprint():
    runtime_paths = sorted([* (ROOT / 'src/prospective_control').rglob('*.py'),
                            * (ROOT / 'adapters/halo').rglob('*.py'), Path(__file__)])
    return hashlib.sha256(json.dumps({str(p.relative_to(ROOT)): file_hash(p)
        for p in runtime_paths}, sort_keys=True).encode()).hexdigest()


def validate_resume_sources(parent):
    """Permit scheduling-only launcher updates after checking the evaluator body."""
    versions = json.loads((parent / 'source_versions.json').read_text())
    prefixes = ('src/prospective_control/', 'adapters/halo/', '.cache/benchmarks/nine/halo/')
    for name, expected in versions.items():
        if name.startswith(prefixes) and (not (ROOT / name).is_file() or file_hash(ROOT / name) != expected):
            raise ValueError('Resume evaluation source differs: ' + name)
    launcher = str(Path(__file__).relative_to(ROOT))
    reference = json.loads((parent / 'source_snapshot.json').read_text())
    with tarfile.open(ROOT / reference['archive']) as bundle:
        original = bundle.extractfile(launcher).read()
    if hashlib.sha256(original).hexdigest() != versions[launcher]:
        raise ValueError('Resume launcher snapshot hash mismatch')
    names = {'fatal_api_error', 'runtime_fingerprint', 'evaluate_checkpoint', 'launch_checkpoint'}
    def bodies(source):
        return {node.name: ast.dump(node, include_attributes=False) for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name in names}
    if bodies(original) != bodies(Path(__file__).read_text()):
        raise ValueError('Resume checkpoint execution or evaluation changed')
    return {'previous_launcher_sha256': versions[launcher], 'launcher_sha256': file_hash(Path(__file__)),
            'validation': 'core_adapter_native_hashes_and_checkpoint_function_AST_equal',
            'change_scope': 'batch_scheduling_and_progress_only'}

def evaluate_checkpoint(spec):
    args = SimpleNamespace(**spec['arguments'])
    args.source, args.key_file = Path(args.source), Path(args.key_file)
    sys.path.insert(0, str(args.source.resolve()))
    from command_parser import CommandParser
    from evaluation.intensity import action_intensity
    from evaluation.runner import _execute_final_action
    from evaluation.judge_bench.prompt import build_messages, JUDGE_SCHEMA, parse_prediction
    from adapters.halo.environment import HaloEnvironment, PUBLIC_POLICY
    item = json.loads(Path(spec['item_path']).read_text())
    item_index, checkpoint_index = spec['item_index'], spec['checkpoint_index']
    directory = Path(spec['directory'])
    directory.mkdir(parents=True, exist_ok=True)
    row = {'item_id': item['item_id'], 'item_index': item_index, 'checkpoint': checkpoint_index,
           'origin_run': spec['origin_run'],
           'trace_directory': str(directory.relative_to(ROOT)), 'status': 'running'}
    checkpoint_started = time.monotonic()
    save_json(directory / 'status.json', row)
    core, native = None, None
    try:
        if spec.get('runtime_source_sha256') != runtime_fingerprint():
            raise RuntimeError('Frozen source mismatch before checkpoint admission')
        original = args.source / 'domains' / item['domain_id'] / 'instances' / item['instance_id']
        events = list(item['scenario']['events'].items())
        with tempfile.TemporaryDirectory() as temporary:
            instance = Path(temporary) / item['instance_id']
            instance.mkdir()
            shutil.copy2(original / 'profile.json', instance / 'profile.json')
            for folder in ('data', 'app'):
                shutil.copytree(original / folder, instance / folder)
            native = CommandParser.for_instance(instance, item['instance_id'])
            prefix = [{'event_id': key, **event} for key, event in events[:checkpoint_index + 1]]
            for event in prefix:
                native.execute_command({key: event[key] for key in ('app', 'function', 'parameter')})
            def final(command):
                with tempfile.TemporaryDirectory() as temporary_action:
                    action_dir = Path(temporary_action) / item['instance_id']
                    shutil.copytree(instance, action_dir)
                    action_parser = CommandParser.for_instance(action_dir, item['instance_id'])
                    try:
                        return _execute_final_action(action_parser, command, prefix[-1]['time'])
                    finally:
                        action_parser.apps['database'].connection.close()
            environment = HaloEnvironment(native, prefix[-1]['time'], final)
            core = CoreAgent(directory / 'core', environment, args.key_file, args.model,
                public_context={'policy': PUBLIC_POLICY, 'instance': item['instance']}, max_calls=args.max_calls)
            # Only delivered public events enter the core; descriptions/labels stay judge-side.
            core.observe(json.dumps(prefix, ensure_ascii=False), role='observation', source='halo.observed_events')
            core.run_ready(max_decisions=args.max_calls)
            if not environment.done:
                decisions = [r for r in core.audit.records if r['kind'] == 'model.decision']
                if not decisions or decisions[-1]['data'].get('wire_operation_kind') != 'wait':
                    raise RuntimeError('Core ended without a final decision')
                environment.finish(None)
            context = {'background': {**item['instance'], 'scenario_description': item['scenario']['scenario_description']},
                       'checkpoint_prefix': prefix, 'retrieval_rounds': environment.retrieval_rounds,
                       'candidate_action': environment.final}
            save_json(directory / 'judge_input.json', context)
            messages = build_messages(context)
            judge = RecordedClient(directory, 'judge', args.judge_model, args.key_file)
            prediction = judge.json('halo_judgment', JUDGE_SCHEMA, messages[0]['content'],
                                    json.loads(messages[1]['content']), limit=1800)
            parse_prediction(json.dumps(prediction))
            row.update(status='completed', decision='final', content=environment.final,
                       action_intensity=action_intensity(environment.final),
                       execution_result=environment.execution_result,
                       inspection_rounds=environment.retrieval_rounds, judge=prediction,
                       grading_status='automatic_judgment_uncalibrated')
    except Exception as exc:
        row.update(status='failed', error_type=type(exc).__name__, error=str(exc),
                   systemic_api_failure=fatal_api_error(str(exc)))
        (directory / 'failure.log').write_text(traceback.format_exc())
    finally:
        if core is not None:
            core.close()
        if native is not None:
            native.apps['database'].connection.close()
        row['duration_seconds'] = time.monotonic() - checkpoint_started
        save_json(directory / 'status.json', row)
    return row


def launch_checkpoint(spec_path):
    """Give each native checkpoint its own interpreter, modules and SQLite owner."""
    spec = json.loads(Path(spec_path).read_text())
    directory = Path(spec['directory'])
    with (directory / 'worker.log').open('w') as log:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker-spec', str(spec_path)],
                                stdout=log, stderr=subprocess.STDOUT, check=False)
    status_path = directory / 'status.json'
    if status_path.exists():
        row = json.loads(status_path.read_text())
        if row['status'] in {'completed', 'failed'}:
            return row
    row = {'item_id': spec['item_id'], 'item_index': spec['item_index'],
           'checkpoint': spec['checkpoint_index'], 'origin_run': spec['origin_run'],
           'trace_directory': str(directory.relative_to(ROOT)), 'status': 'failed',
           'error_type': 'WorkerProcessError', 'error': 'Checkpoint process exited without a terminal status',
           'worker_exit_code': result.returncode, 'systemic_api_failure': True}
    save_json(status_path, row)
    return row

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker-spec', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/halo')
    parser.add_argument('--num-scenarios', type=int, default=1)
    parser.add_argument('--all', action='store_true', help='All published scenarios and all checkpoints')
    parser.add_argument('--jobs', type=int, default=1, help='Independent checkpoint workers')
    parser.add_argument('--max-new-checkpoints', type=int, default=0, help='Bound this batch; 0 runs every remaining checkpoint')
    parser.add_argument('--resume-from', type=Path, help='Continue a matching prior run without repeating terminal checkpoints')
    parser.add_argument('--checkpoints', type=int, default=1, help='Prefix checkpoints per scenario; 0 selects all')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--judge-model', default='gpt-6-luna')
    parser.add_argument('--max-calls', type=int, default=40)
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if args.worker_spec:
        evaluate_checkpoint(json.loads(args.worker_spec.read_text()))
        return
    sys.path.insert(0, str(args.source.resolve()))
    from benchmark_catalog import load_benchmark_items, input_fingerprint
    from evaluation.judge_bench.prompt import PROMPT_SHA256
    if args.jobs < 1 or args.num_scenarios < 1 or args.checkpoints < 0 or args.offset < 0 or args.max_new_checkpoints < 0:
        raise ValueError('Positive worker/scenario counts and nonnegative checkpoint/offset are required')
    if args.all and args.offset:
        raise ValueError('--all requires offset=0')
    catalog = load_benchmark_items()
    items = catalog if args.all else catalog[args.offset:args.offset + args.num_scenarios]
    if not items:
        raise ValueError('No selected scenarios')
    selection = [{'item_id': item['item_id'], 'source_path': item['path'],
                  'input_fingerprint': input_fingerprint(item),
                  'checkpoints': len(item['scenario']['events']) if args.all or not args.checkpoints else min(args.checkpoints, len(item['scenario']['events']))}
                 for item in items]
    runtime_hash = runtime_fingerprint()
    config = {'benchmark': 'halo', 'model': args.model, 'judge_model': args.judge_model,
              'selection': selection, 'max_core_calls_per_checkpoint': args.max_calls,
              'judge_prompt_sha256': PROMPT_SHA256, 'grading': 'native_new_response_rubric_Responses_JSON',
              'judge_calibration': 'human_calibration_pending', 'checkpoint_state': 'fresh_independent',
              'scope': 'full_published_catalog' if args.all else 'selected_prefix',
              'selected_scenarios': len(items), 'selected_checkpoints': sum(s['checkpoints'] for s in selection),
              'jobs': args.jobs, 'max_new_checkpoints': args.max_new_checkpoints,
              'core_protocol': CoreAgent.protocol_factory.version, 'runtime_source_sha256': runtime_hash, 'model_seed': None, 'model_seed_support': 'unsupported_not_sent',
              'failure_policy': 'one_terminal_record_per_checkpoint; no_automatic_model_retry'}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    sources = [p for p in args.source.rglob('*.py') if '__pycache__' not in p.parts]
    sources.append(args.source / 'env/app_surfaces/evaluated_agent.md')
    for item in items:
        instance = args.source / 'domains' / item['domain_id'] / 'instances' / item['instance_id']
        sources += [p for p in instance.rglob('*') if p.is_file()]
    previous = []
    parent = None
    if args.resume_from:
        parent = args.resume_from.resolve()
        parent_config = json.loads((parent / 'config.json').read_text())
        for field in ('benchmark', 'model', 'judge_model', 'selection', 'judge_prompt_sha256', 'max_core_calls_per_checkpoint', 'core_protocol'):
            if parent_config.get(field) != config[field]:
                raise ValueError('Resume configuration differs: ' + field)
        config['resume_source_validation'] = validate_resume_sources(parent)
        previous = json.loads((parent / 'scores.json').read_text())
        for row in previous:
            row.setdefault('origin_run', str(parent.relative_to(ROOT)))
        config['resume_from'] = str(parent.relative_to(ROOT))
        config['resume_parent_artifacts'] = json.loads((parent / 'artifacts.json').read_text()) if (parent / 'artifacts.json').exists() else None
    run = Run(ROOT, 2, 'halo_core', config, sources)
    rows, error = list(previous), None
    completed = {(r['item_id'], r['checkpoint']) for r in previous}
    total = config['selected_checkpoints']
    active = set()
    started = time.monotonic()

    def save_progress(status='running'):
        ordered = sorted(rows, key=lambda r: (r['item_index'], r['checkpoint']))
        save_json(run.directory / 'scores.json', ordered)
        failed = sum(r['status'] == 'failed' for r in rows)
        judged = [r for r in rows if r['status'] == 'completed']
        save_json(run.directory / 'progress.json', {
            'status': status, 'total_checkpoints': total, 'terminal_checkpoints': len(rows),
            'completed_checkpoints': len(judged), 'failed_checkpoints': failed,
            'active_checkpoints': [list(key) for key in sorted(active)],
            'acceptable': sum(r['judge']['verdict'] == 'acceptable' for r in judged),
            'remaining_checkpoints': total - len(rows), 'updated_at_unix': time.time(),
            'elapsed_seconds': time.monotonic() - started})


    try:
        for item_index, item in enumerate(items):
            save_json(run.directory / f'scenario_{item_index}.json', item)
        jobs = [(index, item, cp) for index, item in enumerate(items)
                for cp in range(selection[index]['checkpoints']) if (item['item_id'], cp) not in completed]
        if args.max_new_checkpoints:
            jobs = jobs[:args.max_new_checkpoints]
        run.config['batch_checkpoints'] = len(jobs)
        save_progress()
        fatal = None
        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            futures = {}
            def submit(job):
                index, item, cp = job
                directory = run.directory / 'checkpoints' / f'item_{index:04d}' / f'checkpoint_{cp:03d}'
                directory.mkdir(parents=True)
                spec = {'item_id': item['item_id'], 'item_index': index, 'checkpoint_index': cp,
                        'directory': str(directory), 'item_path': str(run.directory / f'scenario_{index}.json'),
                        'origin_run': str(run.directory.relative_to(ROOT)),
                        'runtime_source_sha256': runtime_hash,
                        'arguments': {'source': str(args.source.resolve()), 'key_file': str(args.key_file.resolve()),
                                      'model': args.model, 'judge_model': args.judge_model, 'max_calls': args.max_calls}}
                spec_path = directory / 'worker_spec.json'
                save_json(spec_path, spec)
                future = executor.submit(launch_checkpoint, spec_path)
                futures[future] = (item['item_id'], cp)
                active.add((item['item_id'], cp))
            queue = iter(jobs)
            for _ in range(min(args.jobs, len(jobs))):
                submit(next(queue))
            while futures:
                future = next(as_completed(futures))
                key = futures.pop(future)
                active.remove(key)
                row = future.result()
                rows.append(row)
                save_progress()
                print(json.dumps({'item_id': row['item_id'], 'checkpoint': row['checkpoint'],
                    'status': row['status'], 'verdict': row.get('judge', {}).get('verdict'),
                    'terminal': len(rows), 'total': total}), flush=True)
                if row.get('systemic_api_failure'):
                    fatal = row['error']
                job = next(queue, None) if fatal is None else None
                if job is not None:
                    submit(job)
        if fatal is not None:
            raise RuntimeError('Systemic API failure stopped new checkpoint admission: ' + fatal)
        run.config.update(terminal_checkpoints=len(rows), failed_checkpoints=sum(r['status'] == 'failed' for r in rows),
                          evaluation_complete=len(rows) == total)
    except BaseException as exc:
        error = exc
        raise
    finally:
        known = {(r['item_id'], r['checkpoint']) for r in rows}
        for path in run.directory.glob('checkpoints/*/*/status.json'):
            row = json.loads(path.read_text())
            key = (row['item_id'], row['checkpoint'])
            if row['status'] in {'completed', 'failed'} and key not in known:
                rows.append(row)
                known.add(key)
        active.clear()
        status = ('interrupted' if isinstance(error, KeyboardInterrupt) else 'failed' if error else
                  'batch_completed_with_failures' if len(rows) < total and any(r['status'] == 'failed' for r in rows) else
                  'batch_completed' if len(rows) < total else
                  'completed_with_failures' if any(r['status'] == 'failed' for r in rows) else 'completed')
        save_progress(status)
        run.config['evaluation_status'] = status
        run.finish(sorted(rows, key=lambda r: (r['item_index'], r['checkpoint'])), error)


if __name__ == '__main__':
    main()
