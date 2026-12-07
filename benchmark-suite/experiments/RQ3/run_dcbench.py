"""Run native DC-Bench paired evaluation with shared-core seed learning and execution."""
import argparse
import asyncio
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import asdict
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run
from prospective_control.evaluation.sdk import record_async_openai
from prospective_control.personal_world.audit import save_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/dcbench')
    parser.add_argument('--scenarios', nargs='+', default=['basic_format_table'])
    parser.add_argument('--runs', type=int, default=1)
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--judge-model', default='openai:gpt-4.1')
    parser.add_argument('--max-calls', type=int, default=300)
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    os.environ['EVAL_FIXTURES_DIR'] = str(args.source.resolve() / 'bench/fixtures')
    from bench.scenarios import SCENARIOS
    from bench.core.orchestrator import run_scenario
    from adapters.dcbench.agent import CoreApproach
    selected = [s for s in SCENARIOS if s.id in args.scenarios or args.scenarios == ['all']]
    if not selected:
        raise ValueError('No selected scenarios')
    config = {'benchmark': 'dcbench', 'model': args.model, 'judge_model': args.judge_model,
              'scenarios': [s.id for s in selected], 'runs': args.runs,
              'comparison': 'same_shared_core_fresh_control_vs_memory_branch_after_native_seed_capture',
              'max_core_calls_per_branch': args.max_calls, 'raw_seed_history_at_query': 'hidden_by_history_cutoff',
              'scoring': 'native_judge_and_combined_programmatic_checks'}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    os.environ['OPENAI_API_KEY'] = args.key_file.read_text().strip()
    sources = [p for p in args.source.rglob('*') if p.is_file() and '__pycache__' not in p.parts
               and p.suffix in {'.py', '.md', '.yaml', '.yml', '.json', '.toml'}]
    run = Run(ROOT, 3, 'dcbench_core', config, sources)
    rows, error = [], None
    async def execute():
        approach = CoreApproach(run.directory / 'episodes', args.model, args.key_file, args.max_calls)
        await approach.setup()
        with record_async_openai(run.directory):
            for scenario in selected:
                control, treatment = await run_scenario(scenario, approach, args.runs, args.judge_model)
                rows.extend(asdict(r) for r in [*control, *treatment])
                save_json(run.directory / 'scores.json', rows)
        await approach.teardown()
    try:
        with (run.directory / 'native.log').open('w') as log, redirect_stdout(log), redirect_stderr(log):
            asyncio.run(execute())
        if any('Judge error:' in r['judge_reasoning'] for r in rows):
            raise RuntimeError('Native judge failed; inspect retained judge traffic')
    except BaseException as exc:
        error = exc
        raise
    finally:
        run.finish(rows, error)


if __name__ == '__main__':
    main()
