"""Run the versioned proactive-agent evaluation suite through native runners."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]

from prospective_control.evaluation.suite import Campaign, campaign_sources, make_plan, runner_command, source_fingerprint
from prospective_control.evaluation.suite_results import read_json
from prospective_control.human_workspace.snapshots import freeze_sources
from prospective_control.personal_world.runner import new_run
from prospective_control.runtime.ownership import WorkspaceOwner

DEFAULT_MANIFEST = ROOT / 'environments/benchmarks/proactive_suite.json'


def main(*, training=False):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--plan', action='store_true', help='Print the selected native commands and exit')
    modes.add_argument('--prepare-only', action='store_true', help='Prepare the selected benchmarks without any model calls')
    parser.add_argument('--manifest', type=Path, default=(DEFAULT_MANIFEST.with_name('training_gym.json') if training else DEFAULT_MANIFEST))
    parser.add_argument('--model')
    parser.add_argument('--only', nargs='+', metavar='BENCHMARK')
    parser.add_argument('--samples-per-benchmark', type=int, help='Target retained, scored rollouts per benchmark')
    parser.add_argument('--sampling-seed', type=int, help='Shuffle the fixed candidate pool reproducibly')
    parser.add_argument('--jobs', type=int, default=1, help='Concurrent native runners after serial dependency preparation')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--resume', type=Path, metavar='CAMPAIGN_DIR')
    parser.add_argument('--retry-failed', action='store_true', help='On resume, explicitly allow a new attempt of failed runners')
    args = parser.parse_args()
    if args.jobs < 1 or (args.retry_failed and not args.resume) or (args.plan and args.resume):
        parser.error('Invalid campaign mode, concurrency or retry arguments')
    mode = 'prepare' if args.prepare_only else 'run'
    try:
        saved = read_json(args.resume / 'campaign.json') if args.resume else None
        if args.resume and saved is None:
            parser.error('Resume requires an existing campaign directory')
        model = args.model or (saved or {}).get('model')
        selection = args.only if args.only is not None else [e['id'] for e in (saved or {}).get('entries', [])]
        saved = saved or {}
        samples = args.samples_per_benchmark if args.samples_per_benchmark is not None else saved.get('samples_per_benchmark')
        seed = args.sampling_seed if args.sampling_seed is not None else saved.get('sampling_seed')
        plan = make_plan(ROOT, args.manifest, model, selection, samples_per_benchmark=samples, sampling_seed=seed)
        if args.plan:
            plan['commands'] = {entry['id']: runner_command(entry, plan['model'], key_file='<key-file>')
                                for entry in plan['entries']}
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        if mode == 'run' and not args.key_file.is_file():
            parser.error('A local --key-file is required for live evaluation')
        paths = campaign_sources(ROOT)
        fingerprint = source_fingerprint(ROOT, paths)
        directory = args.resume.resolve() if args.resume else new_run(
            ROOT / ('.cache/evaluation-suite' if mode == 'prepare' else
                    'outputs/RQ2/training_gym' if training else 'outputs/RQ1/proactive_evaluation'),
            'prepare' if mode == 'prepare' else 'gym' if training else 'suite')
        directory.relative_to(ROOT)
        owner = WorkspaceOwner(directory)
        try:
            campaign = Campaign(ROOT, directory, plan, mode, owner.handle.fileno(), fingerprint)
            if mode == 'run' and not args.resume:
                freeze_sources(directory, ROOT, paths)
            print(f'CAMPAIGN_DIR={directory}', flush=True)
            status = campaign.execute(args.key_file.resolve(), args.jobs, args.retry_failed)
            print(f'REPORT={directory / "report.html"}', flush=True)
            return status
        finally:
            owner.close()
    except (ValueError, OSError) as exc:
        parser.exit(2, f'Evaluation suite: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
