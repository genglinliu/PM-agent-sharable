"""Run the shared core through native Gaia2 ScenarioRunner and validation."""
import argparse
import json
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, file_hash
from prospective_control.personal_world.audit import save_json


def main():
    if '--full' in sys.argv:
        from run_gaia2_full import main as full_main
        return full_main()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data/gaia2/mini/validation.parquet')
    parser.add_argument('--filesystem', type=Path, default=ROOT / 'data/gaia2/filesystem/demo_filesystem')
    parser.add_argument('--categories', nargs='+', default=['execution'])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--num-tasks', type=int, default=1)
    selection.add_argument('--task-ids', nargs='+', help='Exact dataset IDs within the chosen categories')
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--judge-model', default='gpt-4.1')
    parser.add_argument('--max-calls', type=int, default=150)
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if not args.filesystem.is_dir():
        raise FileNotFoundError('Prepare the pinned native Gaia2 filesystem before running')
    os.environ['DEMO_FS_PATH'] = str(args.filesystem.resolve())
    import pyarrow.parquet as pq
    import are.simulation
    from are.simulation.scenario_runner import ScenarioRunner
    from are.simulation.scenarios.config import ScenarioRunnerConfig
    from are.simulation.benchmark.scenario_loader import load_scenario
    from are.simulation.scenarios.scenario_imported_from_json.utils import preprocess_scenario_from_config
    from are.simulation.agents.are_simulation_agent_config import LLMEngineConfig
    from adapters.gaia2.agent import CoreBuilder
    candidates = pq.read_table(args.data).to_pylist()
    if args.task_ids:
        categories = {category.casefold() for category in args.categories}
        by_id = {str(row['id']): row for row in candidates if row['category'].casefold() in categories}
        if len(set(args.task_ids)) != len(args.task_ids) or set(args.task_ids) - by_id.keys():
            parser.error('--task-ids must be unique IDs present in the selected categories')
        selected = [by_id[task_id] for task_id in args.task_ids]
    else:
        selected = []
        for category in args.categories:
            selected += [r for r in candidates if r['category'].casefold() == category.casefold()][:args.num_tasks]
    if not selected:
        raise ValueError('No selected Gaia2 mini tasks; categories=' + str(sorted({r['category'] for r in candidates})))
    config = {'benchmark': 'gaia2_mini', 'model': args.model, 'judge_model': args.judge_model,
              'selection': [{'id': r['id'], 'scenario_id': r['scenario_id'], 'category': r['category'],
                    'scenario_sha256': __import__('hashlib').sha256(r['data'].encode()).hexdigest()} for r in selected],
              'dataset_sha256': file_hash(args.data), 'oracle': False,
              'filesystem_manifest_sha256': file_hash(ROOT / 'environments/benchmarks/gaia2_filesystem_data.json'),
              'generation_time': 'native fixed offset per internal model call',
              'max_core_calls_per_scenario': args.max_calls}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    native_root = Path(are.simulation.__file__).parent
    source = [p for p in native_root.rglob('*.py') if '__pycache__' not in p.parts]
    # Native installed sources may live outside the repository: archive their content separately.
    local_source = ROOT / '.cache/benchmarks/nine/gaia2'
    paths = [p for p in local_source.rglob('*.py') if '__pycache__' not in p.parts]
    run = Run(ROOT, 1, 'gaia2_core', config, paths)
    from prospective_control.human_workspace.snapshots import archive_files
    native = archive_files(ROOT, {'are/simulation/' + str(p.relative_to(native_root)): p.read_bytes() for p in source})
    save_json(run.directory / 'native_source_snapshot.json', native)
    filesystem = archive_files(ROOT, {str(p.relative_to(ROOT)): p.read_bytes()
        for p in args.filesystem.rglob('*') if p.is_file()})
    save_json(run.directory / 'native_filesystem_snapshot.json', filesystem)
    rows, error = [], None
    try:
        from prospective_control.personal_world.audit import Audit
        from are.simulation.agents.llm.litellm import litellm_engine
        os.environ['OPENAI_API_KEY'] = args.key_file.read_text().strip()
        judge_audit = Audit(run.directory / 'judge.jsonl')
        completion = litellm_engine.completion
        def recorded_completion(**request):
            event = judge_audit.append('judge', 'model.request', {'request': {
                k: v for k, v in request.items() if k != 'api_key'}})
            try:
                response = completion(**request)
                usage = response.usage
                judge_audit.append('judge', 'model.response', {
                    'raw_response': response.model_dump(mode='json'),
                    'usage': {'input_tokens': usage.prompt_tokens, 'output_tokens': usage.completion_tokens}}, (event,))
                return response
            except BaseException as exc:
                judge_audit.append('judge', 'model.failure', {'error': str(exc)}, (event,))
                raise
        litellm_engine.completion = recorded_completion
        builder = CoreBuilder(run.directory / 'core', args.model, args.key_file, args.max_calls)
        runner = ScenarioRunner(agent_builder=builder)
        for index, record in enumerate(selected):
            save_json(run.directory / f'scenario_{index}.json', json.loads(record['data']))
            scenario, _ = load_scenario(record['data'], record['scenario_id'], load_completed_events=False)
            if scenario is None:
                raise RuntimeError('Native scenario import failed')
            native_config = ScenarioRunnerConfig(agent='default', model=args.model, oracle=False,
                export=True, output_dir=str(run.directory / f'native_{index}'),
                simulated_generation_time_mode='fixed', max_turns=None,
                judge_engine_config=LLMEngineConfig(model_name=args.judge_model, provider='openai'))
            preprocess_scenario_from_config(scenario, native_config)
            result = runner.run(native_config, scenario)
            row = {'scenario_id': record['scenario_id'], 'category': record['category'],
                   'success': result.success, 'validation': str(result),
                   'exception': str(result.exception) if result.exception else None}
            rows.append(row)
            save_json(run.directory / 'scores.json', rows)
            print(json.dumps(row), flush=True)
            if result.exception:
                raise RuntimeError('Native runner failure: ' + str(result.exception))
    except BaseException as exc:
        error = exc
        raise
    finally:
        if 'completion' in locals():
            litellm_engine.completion = completion
        run.finish(rows, error)


if __name__ == '__main__':
    main()
