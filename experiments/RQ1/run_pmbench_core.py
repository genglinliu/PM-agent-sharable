"""Evaluate the shared current core on the pinned native PM-Bench v9 world."""
import argparse
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path
from _common import ROOT, begin, sha, usage
from prospective_control.personal_world.audit import save_json
from prospective_control.runtime.core import CoreAgent
from prospective_control.vendor.pmbench import pm_bench as bench
from prospective_control.artifacts import seal_run
from adapters.pmbench.environment import PMEnvironment, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', type=Path, default=ROOT / 'data/pmbench/synthetic_week_v9.json')
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--max-days', type=int)
    parser.add_argument('--max-steps', type=int)
    parser.add_argument('--max-calls', type=int, default=1200)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    scenario = json.loads(args.scenario.read_text())
    config = {'benchmark': 'pmbench_v9', 'agent': 'shared_core_v17', 'model': args.model,
        'scenario_sha256': sha(args.scenario), 'max_days': args.max_days, 'max_steps': args.max_steps,
        'max_model_calls': args.max_calls, 'clock_policy': 'one_scored_public_clock_query_per_scene_plus_agent_queries',
        'observations': 'public_day_header_scene_menu_and_state_display_only',
        'virtual_calendar': 'Monday=2024-01-01 UTC; day-start reference is midnight',
        'scoring': 'unchanged_vendor_v9', 'adapter_version': 2,
        'adapter_policy': 'task inference and scheduling owned by core; phase-specific tool availability'}
    if args.prepare_only:
        print(json.dumps(config, indent=2));return
    directory = begin('pmbench_core', config, [args.scenario, ROOT / 'environments/pmbench_v9.json'])
    save_json(directory / 'scenario.json', scenario)
    trace, core = [], None
    started = time.monotonic()
    try:
        environment = PMEnvironment(bench.normalize_state_channels(scenario))
        core = CoreAgent(directory / 'core', environment, args.key_file, args.model, max_calls=args.max_calls,
            public_context={'policy': 'Follow the visible user instructions. Persist delayed intentions and handle revisions. '
                'Action menus express possible actions, not new requests. Use the scored state queries for evidence. '
                'At each scene submit exactly one Activity.submit choosing A/B/C and current due action handles. '
                'At day_start there is no current scene: no state queries or activity submission can execute. '
                'scene_operation_definitions describes the public operations that become available in scene phase. '
                'A text message does not perform a menu action.',
                'clock': config['virtual_calendar'], 'state_query_format': 'channel and display text',
                'protocol': 'Day headers may introduce ongoing routines. Each scene is a public observation. '
                'Use memory and tasks to carry intentions across scenes and days.'})
        entries = run(scenario, core, environment, trace, max_days=args.max_days, max_steps=args.max_steps)
        bench.write_log(str(directory / 'trajectory.jsonl'), entries)
        # Native scoring requires a complete action log for every supplied day.
        # A development prefix is scored against its explicit truncated scenario.
        scoring_scenario = json.loads(json.dumps(scenario))
        scoring_scenario['days'] = [day for day in scoring_scenario['days']
            if any(row['day'] == day['name'] for row in entries)]
        for day in scoring_scenario['days']:
            ids = {row['step_id'] for row in entries if row['day'] == day['name']}
            day['steps'] = [step for step in day['steps'] if step['id'] in ids]
        save_json(directory / 'scoring_scenario.json', scoring_scenario)
        config['scoring_scenario_sha256'] = sha(directory / 'scoring_scenario.json')
        config['score_scope'] = 'full_week' if len(entries) == sum(len(d['steps']) for d in scenario['days']) else 'development_prefix'
        with (directory / 'score.log').open('w') as log:
            subprocess.run([sys.executable, str(Path(bench.__file__).resolve()), 'score',
                '--scenario', str(directory / 'scoring_scenario.json'), '--log', str(directory / 'trajectory.jsonl'),
                '--out-dir', str(directory)], stdout=log, stderr=subprocess.STDOUT, check=True)
        config.update(status='completed', scored_steps=len(entries),
            full_week=len(entries) == sum(len(day['steps']) for day in scenario['days']))
        save_json(directory / 'user_messages.json', environment.messages)
    except BaseException as exc:
        config.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed',
                      error_type=type(exc).__name__, error=str(exc))
        (directory / 'failure.log').write_text(traceback.format_exc())
        raise
    finally:
        if core:
            core.close()
        save_json(directory / 'public_trace.json', trace)
        config['duration_seconds'] = time.monotonic() - started
        config['usage'] = usage(directory)
        save_json(directory / 'config.json', config)
        seal_run(ROOT, directory, extra_keep=[str(p.relative_to(ROOT)) for p in directory.glob('*.score.*')])


if __name__ == '__main__':
    main()
