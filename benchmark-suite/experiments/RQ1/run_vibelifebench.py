"""Run the shared CoreAgent on the native VibeLifeBench eval_set via Terrarium."""
import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
from importlib.metadata import distribution
from pathlib import Path

os.environ.setdefault('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
MANIFEST = ROOT / 'environments/vibelifebench/source.json'
AGENT_IMPORT = 'adapters.vibelifebench.agent:ProspectiveCoreAgent'


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def select_tasks(root, task_ids):
    available = {path.parent.name: path.parent.relative_to(root)
                 for path in sorted((root / 'eval_set').glob('*/*/task.py'))}
    if not available:
        raise ValueError(f'No native-format tasks under {root / "eval_set"}')
    unknown = set(task_ids or ()) - available.keys()
    if unknown:
        raise ValueError(f'Unknown native task ids: {", ".join(sorted(unknown))}')
    return sorted({available[task] for task in task_ids} if task_ids else available.values())


def preflight(root, tasks):
    from adapters.vibelifebench.agent import WORKSPACE_IMAGE

    pins = json.loads(MANIFEST.read_text())
    observed = git(root, 'rev-parse', 'HEAD')
    native = distribution('terrarium')
    terrarium_pin = json.loads(native.read_text('direct_url.json') or '{}').get('vcs_info', {}).get('commit_id')
    if observed != pins['commit'] or terrarium_pin != pins['terrarium_commit']:
        raise ValueError(f'Native revision mismatch: VibeLifeBench={observed}, Terrarium={terrarium_pin}')
    if git(root, 'status', '--porcelain', '--untracked-files=no', '--', 'eval_set', 'capabilities', 'lib',
           'uv.lock', 'pyproject.toml', 'scripts/materialize_envs.py'):
        raise ValueError('Native benchmark tasks, capabilities, libraries and lock must match the pinned checkout')
    patch = MANIFEST.with_name('servers_exclude_newer.patch')
    mock_diff = git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-color',
                    '-U0', '--binary', '--full-index', 'HEAD', '--', 'servers')
    if mock_diff != patch.read_text().strip():
        raise ValueError('Expected exactly the documented mock-server Dockerfile changes')
    seeds = subprocess.run([sys.executable, str(root / 'scripts/materialize_envs.py'), '--check'],
                           capture_output=True, text=True)
    if seeds.returncode:
        raise ValueError(f'Generate the native seed tree with {root / "scripts/materialize_envs.py"}')
    server_names = set()
    for task in tasks:
        card = tomllib.loads((root / task / 'task.toml').read_text())
        server_names.update(card['dependencies']['servers'])
    images = sorted({WORKSPACE_IMAGE, *(f'vibe-agent-benchmark/{name}_mock:latest' for name in server_names)})
    inspect = subprocess.run(['docker', 'image', 'inspect', *images], text=True, capture_output=True)
    if inspect.returncode:
        raise ValueError(f'Docker images unavailable. See environments/vibelifebench/README.md. {inspect.stderr.strip()}')
    return {'vibelifebench_commit': observed, 'terrarium_commit': terrarium_pin,
            'images': {name: image['Id'] for name, image in zip(images, json.loads(inspect.stdout), strict=True)}}


def native_snapshot(root, tasks):
    from prospective_control.human_workspace.snapshots import archive_files

    files = {}
    tracked = git(root, 'ls-files', '--', 'capabilities', 'lib', 'servers', 'uv.lock', 'pyproject.toml', 'scripts/materialize_envs.py',
                  *map(str, tasks))
    for name in tracked.splitlines():
        path = root / name
        files['VibeLifeBench/' + name] = path.read_bytes()
    native = distribution('terrarium')
    for entry in native.files or ():
        if entry.parts[:1] == ('terrarium',) and entry.suffix != '.pyc':
            files['Terrarium/' + str(entry)] = native.locate_file(entry).read_bytes()
    return archive_files(ROOT, files)


def summarize(job_dir):
    scores, usage = [], {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'cached_tokens': 0}
    for trial_dir in sorted(job_dir.iterdir()) if job_dir.is_dir() else []:
        result_path = trial_dir / 'result.json'
        if not result_path.is_file():
            continue
        result = json.loads(result_path.read_text())
        deliveries = trial_dir / 'agent/core_deliveries.json'
        statuses = json.loads(deliveries.read_text()) if deliveries.is_file() else []
        scores.append({
            'trial': trial_dir.name,
            'task': result['task_info']['name'],
            'score': (result.get('checker_result') or {}).get('score'),
            'exception': result.get('exception_info'),
            'n_deliveries': len(statuses),
            'delivery_issues': [row for row in statuses if row['status'] != 'waiting'],
        })
        for audit in trial_dir.rglob('audit.jsonl'):
            for line in audit.read_text().splitlines():
                row = json.loads(line)
                if row['kind'] != 'model.response':
                    continue
                tokens = row['data'].get('usage') or {}
                usage['calls'] += 1
                usage['input_tokens'] += tokens.get('input_tokens') or 0
                usage['output_tokens'] += tokens.get('output_tokens') or 0
                usage['cached_tokens'] += (tokens.get('input_tokens_details') or {}).get('cached_tokens') or 0
    return scores, usage


def run(root, tasks, args, config):
    import tomli_w
    from prospective_control.artifacts import seal_run
    from prospective_control.human_workspace.snapshots import freeze_sources
    from prospective_control.personal_world.audit import save_json
    from prospective_control.personal_world.runner import new_run

    run_dir = new_run(ROOT / 'outputs/RQ1/vibelifebench_core', 'core')
    job_dir = run_dir / 'terrarium'
    config.update(status='running', n_expected_trials=len(tasks) * args.attempts)
    save_json(run_dir / 'config.json', config)
    started = time.monotonic()
    print(f'RUN_DIR={run_dir}', flush=True)
    try:
        local = [ROOT / 'adapters/vibelifebench', ROOT / 'src/prospective_control']
        freeze_sources(run_dir, ROOT, [Path(__file__), Path(__file__).with_name('run_benchmark.sh'),
                                       *MANIFEST.parent.iterdir(),
                                       *(p for folder in local for p in folder.rglob('*.py'))])
        save_json(run_dir / 'native_source_snapshot.json', native_snapshot(root, tasks))
        # Keep model credentials out of the native config and archived evidence.
        environment = dict(os.environ, VLB_CORE_KEY_FILE=str(args.key_file.resolve()),
                           VIBE_AGENT_BENCHMARK_ROOT=str(root),
                           PYTHONPATH=os.pathsep.join([str(root), str(ROOT), str(ROOT / 'src')]))
        parameters = {'core_root': str(run_dir / 'core_live'), 'reasoning_effort': args.reasoning_effort,
                      'max_calls': args.max_calls, 'max_decisions': args.max_decisions,
                      'context_budget_tokens': args.context_budget_tokens, 'bounded_events': args.bounded_events,
                      'event_observation_decisions': args.event_observation_decisions}
        native_config = {'job_name': run_dir.name, 'job_dir': str(job_dir), 'resume': False,
                         'tasks': list(map(str, tasks)), 'n_attempts': args.attempts,
                         'n_concurrent_trials': args.concurrent, 'agent_exec_timeout_sec': args.timeout,
                         'agents': [{'name': 'prospective_core', 'import_path': AGENT_IMPORT,
                                     'model_name': args.model, 'kwargs': parameters}]}
        toml_path = run_dir / 'terrarium.toml'
        toml_path.write_text(tomli_w.dumps(native_config))
        with (run_dir / 'terrarium.log').open('w') as log:
            config['terrarium_exit_code'] = subprocess.run(
                [str(Path(sys.executable).with_name('terrarium')), 'run', '-c', str(toml_path)],
                cwd=root, env=environment, stdout=log, stderr=subprocess.STDOUT, check=False,
            ).returncode
        scores, usage = summarize(job_dir)
        save_json(run_dir / 'scores.json', scores)
        save_json(run_dir / 'usage.json', {**usage, 'cost_usd': None})
        complete = (config['terrarium_exit_code'] == 0 and len(scores) == config['n_expected_trials']
                    and all(row['score'] is not None and row['n_deliveries'] and not row['exception'] and not row['delivery_issues']
                            for row in scores))
        config['status'] = 'completed' if complete else 'completed_with_failures'
    except BaseException as exc:
        config.update(status='interrupted_or_failed', error=str(exc))
        raise
    finally:
        config['duration_seconds'] = time.monotonic() - started
        save_json(run_dir / 'config.json', config)
        seal_run(ROOT, run_dir, extra_keep={str((run_dir / name).relative_to(ROOT))
                 for name in ('scores.json', 'native_source_snapshot.json') if (run_dir / name).is_file()})
    return 0 if complete else 1


def main():
    from adapters.vibelifebench.environment import DEFAULT_CONTEXT_BUDGET

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vlb-root', type=Path, default=ROOT / '.cache/benchmarks/vibelifebench')
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--key-file', type=Path)
    parser.add_argument('--reasoning-effort', default='low', choices=['low', 'medium', 'high'])
    parser.add_argument('--tasks', nargs='+', help='Native eval_set task IDs. Default: all 20.')
    parser.add_argument('--attempts', type=int, default=1)
    parser.add_argument('--concurrent', type=int, default=1)
    parser.add_argument('--timeout', type=int, default=28800, help='Per-trial native timeout in seconds')
    parser.add_argument('--max-decisions', type=int, default=20, help='Core decision limit per event')
    parser.add_argument('--max-calls', type=int, default=500, help='Core model call limit per trial')
    parser.add_argument('--context-budget-tokens', type=int, default=DEFAULT_CONTEXT_BUDGET)
    parser.add_argument('--bounded-events', action='store_true',
                        help='End each event turn after a reply and stop model calls after a delivery error')
    parser.add_argument('--event-observation-decisions', type=int, default=0,
                        help='Begin the action or reply phase after this many decisions per event (0 disables)')
    parser.add_argument('--prepare-only', action='store_true', help='Check pins, imports and Docker images without a model key')
    args = parser.parse_args()
    if min(args.attempts, args.concurrent, args.timeout, args.max_decisions,
           args.max_calls, args.context_budget_tokens) <= 0:
        parser.error('Trial, timeout and budget arguments must be positive')
    if not 0 <= args.event_observation_decisions < args.max_decisions:
        parser.error('The observation phase must leave remaining decisions for action or reply')
    if not args.prepare_only and (args.key_file is None or not args.key_file.is_file()):
        parser.error('A local --key-file is required for live evaluation')
    root = args.vlb_root.resolve()
    try:
        tasks = select_tasks(root, args.tasks)
        runtime = preflight(root, tasks)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'VibeLifeBench preflight failed: {exc}\n')
    config = {'benchmark': 'vibelifebench', 'split': 'public_native_eval_set', 'tasks': list(map(str, tasks)),
              'runtime': runtime, 'agent_import': AGENT_IMPORT, 'model': args.model,
              'model_backend': 'OpenAI Responses', 'reasoning_effort': args.reasoning_effort,
              'model_seed': None, 'model_seed_support': 'unsupported_not_sent',
              'clock': 'fixed public event timestamp; host wakes core on public deliveries',
              'attempts': args.attempts, 'concurrent': args.concurrent, 'timeout_sec': args.timeout,
              'max_decisions_per_event': args.max_decisions, 'max_model_calls_per_trial': args.max_calls,
              'context_budget_tokens': args.context_budget_tokens, 'bounded_events': args.bounded_events,
              'event_observation_decisions': args.event_observation_decisions}
    if args.prepare_only:
        print(json.dumps(config, indent=2))
        return 0
    return run(root, tasks, args, config)


if __name__ == '__main__':
    raise SystemExit(main())
