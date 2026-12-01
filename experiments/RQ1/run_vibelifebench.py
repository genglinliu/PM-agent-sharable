"""Run the shared core as the tested agent on VibeLifeBench's eval_set via Terrarium.

The pinned VibeLifeBench tasks, mock services, Terrarium runner and rubrics run unchanged
(patched images as recorded in environments/vibelifebench/); only the OpenClaw agent is
replaced by adapters/vibelifebench. Run with the benchmark environment's Python
(environments/vibelifebench/README.md), from any directory.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

VLB_PIN = 'e55744876a4928fa36772f64952bbe3581ed16ca'
TERRARIUM_PIN = '7d641ea587687e7360f2bf74951b9353c2894b18'
OPENCLAW_IMAGE = 'terrarium/openclaw:latest'
AGENT_IMPORT = 'adapters.vibelifebench.agent:ProspectiveCoreAgent'


def git_head(path):
    return subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()


def terrarium_commit():
    from importlib.metadata import distribution
    text = distribution('terrarium').read_text('direct_url.json') or '{}'
    return json.loads(text).get('vcs_info', {}).get('commit_id')


def checks(args, vlb):
    """Zero-model preflight: pins, patched images and task list."""
    images = set(subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'],
                                capture_output=True, text=True, check=True).stdout.split())
    servers = sorted(p.name for p in (vlb / 'servers').glob('*_mock'))
    missing = [s for s in servers if f'vibe-agent-benchmark/{s}:latest' not in images]
    unpatched = [s for s in servers if '--exclude-newer' not in (vlb / 'servers' / s / 'Dockerfile').read_text()]
    tasks = sorted(str(p.parent.relative_to(vlb)) for p in (vlb / 'eval_set').glob('*/*/task.py'))
    if args.tasks:
        chosen = [t for t in tasks if t.split('/')[-1] in set(args.tasks)]
        unknown = set(args.tasks) - {t.split('/')[-1] for t in chosen}
        if unknown:
            raise SystemExit(f'Unknown task ids: {sorted(unknown)}')
        tasks = chosen
    result = {'vibelifebench_commit': git_head(vlb), 'terrarium_commit': terrarium_commit(),
              'mock_images_missing': missing, 'dockerfiles_unpatched': unpatched,
              'openclaw_image_present': OPENCLAW_IMAGE in images, 'tasks': tasks,
              'key_file_present': args.key_file.is_file()}
    problems = []
    if result['vibelifebench_commit'] != VLB_PIN:
        problems.append(f'VibeLifeBench at {result["vibelifebench_commit"]}, expected {VLB_PIN}')
    if result['terrarium_commit'] != TERRARIUM_PIN:
        problems.append(f'Terrarium at {result["terrarium_commit"]}, expected {TERRARIUM_PIN}')
    if missing or unpatched or not result['openclaw_image_present']:
        problems.append('images missing or Dockerfiles unpatched; see environments/vibelifebench/README.md')
    if not result['key_file_present']:
        problems.append(f'key file not found: {args.key_file}')
    result['problems'] = problems
    return result


def summarize(job_dir, vlb):
    """Per-task scores and core usage, with OpenRouter-reported cost when present."""
    rows = []
    for trial in sorted(p for p in job_dir.iterdir() if p.is_dir() and (p / 'result.json').exists()):
        result = json.loads((trial / 'result.json').read_text())
        usage = {'calls': 0, 'input_tokens': 0, 'cached_tokens': 0, 'output_tokens': 0,
                 'reasoning_tokens': 0, 'cost_usd': 0.0}
        for audit in trial.rglob('audit.jsonl'):
            for line in audit.read_text().splitlines():
                row = json.loads(line)
                if row.get('kind') != 'model.response':
                    continue
                u = row['data'].get('usage') or {}
                usage['calls'] += 1
                usage['input_tokens'] += u.get('input_tokens') or 0
                usage['output_tokens'] += u.get('output_tokens') or 0
                usage['cached_tokens'] += (u.get('input_tokens_details') or {}).get('cached_tokens') or 0
                usage['reasoning_tokens'] += (u.get('output_tokens_details') or {}).get('reasoning_tokens') or 0
                usage['cost_usd'] += u.get('cost') or 0.0
        task = result['task_info']['path'].rstrip('/').split('/')[-1]
        domain = next((p.parent.name for p in (vlb / 'eval_set').glob(f'*/{task}')), None)
        errors = trial / 'agent' / 'core_errors.json'
        rows.append({'domain': domain, 'task': task, 'trial': trial.name,
                     'score': (result.get('checker_result') or {}).get('score'),
                     'exception': result.get('exception_info'),
                     'duration_sec': (result.get('timing') or {}).get('duration_sec'),
                     'core_delivery_errors': len(json.loads(errors.read_text())) if errors.exists() else None,
                     'usage': usage})
    scores = [r['score'] or 0.0 for r in rows]
    return {'trials': rows, 'n_trials': len(rows), 'mean_score': sum(scores) / len(scores) if scores else None,
            'cost_usd_reported': sum(r['usage']['cost_usd'] for r in rows),
            'cost_status': 'sum of OpenRouter usage.cost per response'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vlb-root', type=Path, default=Path(os.environ.get('VLB_ROOT', '/local/gzkang/VibeLifeBench')))
    parser.add_argument('--model', default='z-ai/glm-5.2', help='OpenRouter model id for the core')
    parser.add_argument('--key-file', type=Path, default=Path.home() / 'keys/openrouter.txt')
    parser.add_argument('--reasoning-effort', default='low', choices=['low', 'medium', 'high'])
    parser.add_argument('--tasks', nargs='*', default=None, help='eval_set task ids; default all 20')
    parser.add_argument('--attempts', type=int, default=1)
    parser.add_argument('--concurrent', type=int, default=4)
    parser.add_argument('--timeout', type=int, default=28800, help='Per-trial agent execution timeout (s)')
    parser.add_argument('--max-decisions', type=int, default=20, help='Core decisions per delivered event')
    parser.add_argument('--max-calls', type=int, default=10000, help='Core model calls per trial')
    parser.add_argument('--evidence-window', type=int, default=15)
    parser.add_argument('--max-output-tokens', type=int, default=8000,
                        help='Core decision output limit incl. reasoning (core default 4000)')
    parser.add_argument('--retained-reads', type=int, default=20,
                        help='Earlier distinct read results kept in the core context (core default 8)')
    parser.add_argument('--transport', choices=['tools', 'json_schema'], default='tools',
                        help='Core decision transport: one native tool call (default) or one strict JSON object')
    parser.add_argument('--clock', choices=['event', 'wall'], default='event',
                        help='Core time: timestamp in each event header (default) or host wall clock')
    parser.add_argument('--stop-after-message', action='store_true',
                        help='End each event at the first sent message (default: continue ready work)')
    parser.add_argument('--provider-order', default='deepinfra/fp4/flex,deepinfra/fp4,baseten/fp8',
                        help='Pinned OpenRouter providers, no fallback; empty string uses default routing')
    parser.add_argument('--prepare-only', action='store_true', help='Preflight only; no model calls')
    args = parser.parse_args()

    vlb = args.vlb_root.resolve()
    providers = [p.strip() for p in args.provider_order.split(',') if p.strip()]
    preflight = checks(args, vlb)
    config = {'benchmark': 'vibelifebench', 'split': 'eval_set (20 public native-format tasks)',
        'pins': {'vibelifebench': VLB_PIN, 'terrarium': TERRARIUM_PIN, 'openclaw_workspace_image': '2026.7.1'},
        'agent': 'shared_core (CoreAgent protocol 17)', 'agent_import_path': AGENT_IMPORT,
        'model': args.model, 'model_backend': 'OpenRouter Responses, strict JSON schema, require_parameters',
        'reasoning_effort': args.reasoning_effort, 'attempts': args.attempts, 'concurrent': args.concurrent,
        'timeout_sec': args.timeout, 'max_decisions_per_event': args.max_decisions,
        'max_model_calls': args.max_calls, 'evidence_window': args.evidence_window,
        'retained_read_limit': args.retained_reads, 'max_output_tokens': args.max_output_tokens,
        'stop_after_message': args.stop_after_message, 'decision_transport': args.transport,
        'provider_routing': {'order': providers, 'allow_fallbacks': False} if providers else 'openrouter_default',
        'model_seed': None, 'model_seed_support': 'unsupported_not_sent',
        'clock': ('event header timestamp (+ elapsed wall time within an event); the same timestamp is in the '
                  'message text OpenClaw receives' if args.clock == 'event' else 'host wall clock, as OpenClaw'),
        'task_prompt': 'not passed, same as the OpenClaw baseline (upstream task.py does not inject PROMPT)',
        'public_context': 'adapter PROTOCOL plus OpenClaw bootstrap files present at the workspace root',
        'baseline_for_comparison': 'native OpenClaw, same model/tasks/images, reasoning_effort=xhigh',
        'deviations_from_baseline': [f'reasoning_effort {args.reasoning_effort} (baseline xhigh)',
            'OpenRouter provider pinned (baseline used default routing; its providers are not recorded)',
            *(['core clock follows event header timestamps; OpenClaw reads its container wall clock'] if args.clock == 'event' else []),
            'file tools are read/list/write/append under the workspace; no shell exec tool',
            'every rendered event is delivered to the core as a user-channel message'],
        # Changes made after observing VibeLifeBench runs (galapagos_no_us_transit is one of the 20 eval tasks).
        'evaluation_driven_changes': [
            'core: invalid reminder repeat fields, truncated responses and malformed JSON-string dictionary '
            'arguments are repairable ValueErrors instead of session-disabling errors (2026-11-25)',
            'adapter: stop_after_message=False; pinned OpenRouter providers (2026-11-25)',
            'core: retained_read_limit session attribute (default 8 unchanged); set per run here (2026-11-25)',
            'adapter: event-header clock, because a wall clock after the task timeline made the core treat the trip as past (2026-11-25)',
            'core: compact-protocol max_output_tokens session attribute (default 4000); 8000 here after truncated decisions (2026-11-25)',
            'launcher: provider order deepinfra/fp4 then baseten/fp8 for cost (2026-11-29)',
            'core: optional native tool-call decision transport (same protocol schema and validation); used here '
            'because GLM-5.2 and DeepSeek-V4-Pro failed the strict JSON transport (2026-11-29)',
            'launcher cost settings: reasoning low, evidence window 15, retained reads 20, 20 decisions per event, '
            'timeout 8h, DeepInfra flex first (2026-11-29)',
            'adapter: setup creates /terrarium/openclaw (mode 1777) as the OpenClaw agent setup does; tasks '
            'upload files there and failed with NotFound without it (2026-11-30)',
            'core: untyped ({}) tool argument schemas travel as JSON-encoded text; OpenAI strict schemas '
            'rejected the empty schema with HTTP 400 (2026-11-30)',
            'adapter: an identical read within one delivery returns the recorded result without a service call; '
            'luna trials repeated 50-64% of calls in the heaviest events (2026-11-30)',
            'core: with 3 decisions left in a delivery and no message sent, the context tells the model to reply; '
            'luna trials ended key events with no reply after the budget ran out (2026-11-30)'],
        'preflight': preflight}
    if args.prepare_only or preflight['problems']:
        print(json.dumps(config, indent=2, ensure_ascii=False))
        if preflight['problems']:
            raise SystemExit('Preflight failed: ' + '; '.join(preflight['problems']))
        return

    from prospective_control.artifacts import seal_run
    from prospective_control.human_workspace.snapshots import freeze_sources
    from prospective_control.personal_world.audit import save_json
    from prospective_control.personal_world.runner import new_run

    directory = new_run(ROOT / 'outputs' / 'RQ1' / 'vibelifebench', 'core')
    job_dir = directory / 'terrarium'
    config.update(status='running', run_dir=str(directory))
    save_json(directory / 'config.json', config)
    sources = [p for folder in ['src/prospective_control', 'adapters/vibelifebench'] for p in (ROOT / folder).rglob('*.py')
               if '__pycache__' not in p.parts]
    freeze_sources(directory, ROOT, sources + [Path(__file__).resolve(),
                                               *sorted((ROOT / 'environments/vibelifebench').glob('*'))])
    print('RUN_DIR=' + str(directory), flush=True)

    def quote(value):
        return json.dumps(str(value))
    toml = [f'job_name = {quote(directory.name)}', f'job_dir = {quote(job_dir)}',
            'tasks = [' + ', '.join(quote(t) for t in preflight['tasks']) + ']',
            f'n_attempts = {args.attempts}', f'n_concurrent_trials = {args.concurrent}',
            f'agent_exec_timeout_sec = {args.timeout}', 'resume = false', '',
            '[[agents]]', 'name = "prospective_core"', f'import_path = {quote(AGENT_IMPORT)}',
            f'model_name = {quote(args.model)}', '', '[agents.kwargs]',
            f'key_file = {quote(args.key_file.resolve())}', f'core_root = {quote(directory / "core_live")}',
            f'reasoning_effort = {quote(args.reasoning_effort)}', f'max_decisions = {args.max_decisions}',
            f'max_calls = {args.max_calls}', f'evidence_window = {args.evidence_window}',
            f'retained_read_limit = {args.retained_reads}', f'max_output_tokens = {args.max_output_tokens}',
            f'stop_after_message = {str(args.stop_after_message).lower()}', f'clock = {quote(args.clock)}', f'transport = {quote(args.transport)}',
            'provider_order = [' + ', '.join(quote(p) for p in providers) + ']', '']
    toml_path = directory / 'terrarium.toml'
    toml_path.write_text('\n'.join(toml))
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / 'src'), str(vlb)]))
    started = time.monotonic()
    try:
        config['terrarium_exit_code'] = subprocess.run(
            [str(Path(sys.executable).parent / 'terrarium'), 'run', '-c', str(toml_path)],
            cwd=vlb, env=environment).returncode
        summary = summarize(job_dir, vlb) if job_dir.exists() else {'n_trials': 0}
        save_json(directory / 'summary.json', summary)
        config['status'] = 'completed' if config['terrarium_exit_code'] == 0 and summary['n_trials'] == \
            len(preflight['tasks']) * args.attempts else 'completed_with_failures'
        config.update(mean_score=summary.get('mean_score'), cost_usd_reported=summary.get('cost_usd_reported'))
    except BaseException as exc:
        config.update(status='interrupted_or_failed', error=str(exc))
        raise
    finally:
        config['duration_seconds'] = time.monotonic() - started
        save_json(directory / 'config.json', config)
        print(json.dumps({k: config.get(k) for k in ('status', 'mean_score', 'cost_usd_reported', 'duration_seconds')}),
              flush=True)
        if config['status'] != 'running':
            try:
                seal_run(ROOT, directory)
            except Exception as exc:
                config['archive_error'] = str(exc)
                save_json(directory / 'config.json', config)
                print('ARCHIVE_ERROR=' + str(exc), flush=True)


if __name__ == '__main__':
    main()
