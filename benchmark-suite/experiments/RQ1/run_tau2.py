"""Run the shared core in native tau2 v0.2.0 orchestration and evaluation."""
import argparse
import json
import os
import time
import traceback
from pathlib import Path
from _common import ROOT, begin, usage, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/tau2_v020')
    parser.add_argument('--domains', nargs='+', default=['retail', 'airline', 'telecom'])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--num-tasks', type=int, default=1)
    selection.add_argument('--task-ids', nargs='+', help='Exact native task IDs within one domain')
    parser.add_argument('--trials', type=int, default=1)
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--user-model', default='gpt-6-luna')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--max-steps', type=int, default=80)
    parser.add_argument('--max-calls', type=int, default=200)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    os.environ['TAU2_DATA_DIR'] = str(args.source.resolve() / 'data')
    os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
    from tau2.run import get_tasks, run_task
    from tau2.registry import registry
    from tau2.evaluator.evaluator import EvaluationType
    from loguru import logger
    from prospective_control.personal_world.audit import save_json
    from prospective_control.artifacts import seal_run
    from adapters.tau2.agent import TauCoreAgent
    from adapters.tau2.user import ResponsesUser
    if args.task_ids and (len(args.domains) != 1 or len(set(args.task_ids)) != len(args.task_ids)):
        parser.error('--task-ids requires one domain and unique task IDs')
    tasks = [(domain, task) for domain in args.domains for task in get_tasks(
        domain, task_ids=args.task_ids, num_tasks=None if args.task_ids else args.num_tasks)]
    config = {'benchmark': 'tau2_v0.2.0', 'commit': 'f8de30c298689cbe0117d76a378e7315a17e5bd8',
        'model': args.model, 'user_model': args.user_model, 'user_transport': 'responses_json_user_v1',
        'user_policy': 'native_UserSimulator_system_prompt_role_flip_tools_and_stop',
        'selection': [{'domain': d, 'task_id': t.id, 'task_sha256': __import__('hashlib').sha256(t.model_dump_json().encode()).hexdigest()} for d,t in tasks],
        'trials': args.trials, 'environment_seed': args.seed, 'max_steps': args.max_steps,
        'max_errors': 10, 'max_core_calls_per_episode': args.max_calls, 'evaluation_type': 'ALL',
        'core_clock': 'fixed reference epoch; public domain policy supplies business dates',
        'agent': 'shared_core_v20', 'upstream_modifications': []}
    if args.prepare_only:
        print(json.dumps(config, indent=2));return
    sources = [p for folder in ['src', 'data/tau2/domains', 'data/tau2/user_simulator'] for p in (args.source / folder).rglob('*')
               if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc'}]
    sources.extend([args.source / 'pyproject.toml', args.source / 'README.md'])
    directory = begin('tau2_core', config, sources)
    logger.remove();logger.add(str(directory / 'native.log'), level='DEBUG')
    registry.register_agent(TauCoreAgent, 'personal_core')
    registry.register_user(ResponsesUser, 'responses_user')
    TauCoreAgent.output_root, TauCoreAgent.key_file = directory / 'core', args.key_file
    TauCoreAgent.instances, TauCoreAgent.max_core_calls = [], args.max_calls
    ResponsesUser.directory, ResponsesUser.key_file, ResponsesUser.instances = directory, args.key_file, []
    rows = []
    started = time.monotonic()
    try:
        for domain, task in tasks:
            for trial in range(args.trials):
                before = len(TauCoreAgent.instances)
                try:
                    simulation = run_task(domain=domain, task=task, agent='personal_core', user='responses_user',
                        llm_agent=args.model, llm_user=args.user_model, max_steps=args.max_steps,
                        max_errors=10, evaluation_type=EvaluationType.ALL, seed=args.seed + trial)
                    target = directory / f'{domain}_{task.id}_{trial}.json'
                    target.write_text(simulation.model_dump_json(indent=2))
                    row = {'domain': domain, 'task_id': task.id, 'trial': trial, 'status': 'completed',
                           'reward': simulation.reward_info.reward, 'termination': simulation.termination_reason.value}
                except Exception as exc:
                    row = {'domain': domain, 'task_id': task.id, 'trial': trial, 'status': 'failed',
                           'error': str(exc), 'reward': None}
                    (directory / f'failure_{domain}_{task.id}_{trial}.log').write_text(traceback.format_exc())
                finally:
                    for agent in TauCoreAgent.instances[before:]:
                        agent.close()
                rows.append(row)
                save_json(directory / 'scores.json', rows)
                print(json.dumps(row), flush=True)
        config['status'] = 'completed' if all(r['status'] == 'completed' for r in rows) else 'completed_with_failures'
        config['success_rate_including_failures'] = sum(r.get('reward') == 1 for r in rows) / len(rows)
    except BaseException as exc:
        config.update(status='interrupted_or_failed', error=str(exc))
        raise
    finally:
        config['duration_seconds'] = time.monotonic() - started
        config['usage'] = usage(directory)
        save_json(directory / 'config.json', config)
        save_json(directory / 'scores.json', rows)
        seal_run(ROOT, directory, extra_keep=[str((directory / 'scores.json').relative_to(ROOT))])


if __name__ == '__main__':
    main()
