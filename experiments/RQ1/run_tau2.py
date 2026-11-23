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
    parser.add_argument('--num-tasks', type=int, default=1)
    parser.add_argument('--trials', type=int, default=1)
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--user-model', default='gpt-6-luna')
    parser.add_argument('--user-transport', choices=['responses_json', 'native'], default='responses_json',
                        help="'native' runs the unmodified tau2 user simulator through LiteLLM chat completions")
    parser.add_argument('--user-reasoning-effort', choices=['low', 'medium', 'high', 'none'], default='low',
                        help="'none' omits the parameter, as required by non-reasoning user models such as gpt-4.1")
    parser.add_argument('--user-temperature', type=float, default=None,
                        help='Sampling temperature for the user simulator; omitted when unset')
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
    from adapters.tau2.user import NativeUser, ResponsesUser
    native_user = args.user_transport == 'native'
    user_model, user_arguments = args.user_model, None
    if native_user:
        from tau2.config import DEFAULT_LLM_TEMPERATURE_USER
        user_arguments = {'temperature': DEFAULT_LLM_TEMPERATURE_USER if args.user_temperature is None
                          else args.user_temperature}
        # LiteLLM reads its key from the process environment and routes by model prefix.
        key = args.key_file.read_text().strip() if args.key_file.exists() else ''
        if key.startswith('sk-or-'):
            os.environ['OPENROUTER_API_KEY'] = key
            user_model = user_model if user_model.startswith('openrouter/') else 'openrouter/' + user_model
        elif key:
            os.environ['OPENAI_API_KEY'] = key
    tasks = [(domain, task) for domain in args.domains for task in get_tasks(domain, num_tasks=args.num_tasks)]
    config = {'benchmark': 'tau2_v0.2.0', 'commit': 'f8de30c298689cbe0117d76a378e7315a17e5bd8',
        'model': args.model, 'user_model': args.user_model,
        **({'user_transport': 'native_litellm_chat_completions', 'user_litellm_model': user_model,
            'user_llm_args': user_arguments, 'user_policy': 'unmodified_native_UserSimulator'} if native_user else
           {'user_transport': 'responses_json_user_v1', 'user_reasoning_effort': args.user_reasoning_effort,
            'user_temperature': args.user_temperature,
            'user_policy': 'native_UserSimulator_system_prompt_role_flip_tools_and_stop'}),
        'selection': [{'domain': d, 'task_id': t.id, 'task_sha256': __import__('hashlib').sha256(t.model_dump_json().encode()).hexdigest()} for d,t in tasks],
        'trials': args.trials, 'environment_seed': args.seed, 'max_steps': args.max_steps,
        'max_errors': 10, 'max_core_calls_per_episode': args.max_calls, 'evaluation_type': 'ALL',
        'core_clock': 'fixed reference epoch; public domain policy supplies business dates',
        'agent': 'shared_core_v17', 'upstream_modifications': []}
    if args.prepare_only:
        print(json.dumps(config, indent=2));return
    sources = [p for folder in ['src', 'data/tau2/domains', 'data/tau2/user_simulator'] for p in (args.source / folder).rglob('*')
               if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc'}]
    sources.extend([args.source / 'pyproject.toml', args.source / 'README.md'])
    directory = begin('tau2_core', config, sources)
    logger.remove();logger.add(str(directory / 'native.log'), level='DEBUG')
    registry.register_agent(TauCoreAgent, 'personal_core')
    registry.register_user(ResponsesUser, 'responses_user')
    registry.register_user(NativeUser, 'native_audited_user')
    NativeUser.directory, NativeUser.instances = directory, []
    TauCoreAgent.output_root, TauCoreAgent.key_file = directory / 'core', args.key_file
    TauCoreAgent.instances, TauCoreAgent.max_core_calls = [], args.max_calls
    ResponsesUser.directory, ResponsesUser.key_file, ResponsesUser.instances = directory, args.key_file, []
    ResponsesUser.reasoning_effort = None if args.user_reasoning_effort == 'none' else args.user_reasoning_effort
    ResponsesUser.temperature = args.user_temperature
    rows = []
    started = time.monotonic()
    try:
        for domain, task in tasks:
            for trial in range(args.trials):
                before = len(TauCoreAgent.instances)
                try:
                    simulation = run_task(domain=domain, task=task, agent='personal_core',
                        user='native_audited_user' if native_user else 'responses_user',
                        llm_agent=args.model, llm_user=user_model, llm_args_user=user_arguments,
                        max_steps=args.max_steps,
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
