"""Run full shared-core conversations with native ProActEval search, users and scoring."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, RecordedClient, file_hash
from prospective_control.personal_world.audit import save_json
from prospective_control.runtime.core import CoreAgent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/proact')
    parser.add_argument('--num-scenarios', type=int, default=1)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--model', default='gpt-6-luna')
    parser.add_argument('--user-model', default='gpt-6-luna')
    parser.add_argument('--judge-model', default='gpt-6-luna')
    parser.add_argument('--max-calls', type=int, default=150)
    parser.add_argument('--max-turns', type=int, default=None)
    parser.add_argument('--idle-seconds', type=float, default=5.)
    parser.add_argument('--max-searches', type=int, default=20)
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    os.environ['ANONYMIZED_TELEMETRY'] = 'False'
    os.environ['XDG_CACHE_HOME'] = str(ROOT / '.cache/native_models')
    sys.path.insert(0, str(args.source.resolve()))
    from experiments.ProactiveBench.generation.models import Scenario
    from experiments.ProactiveBench.eval.user_simulator import BenchmarkUserSimulator
    from experiments.ProactiveBench.eval.coverage_judge import CoverageJudge
    from experiments.ProactiveBench.eval.models import ConversationResult, TurnTrace
    from experiments.ProactiveBench.eval.evaluator import ProactiveBenchEvaluator
    from adapters.proact.environment import ProActEnvironment, NativeTransport
    paths = sorted((args.source / 'experiments/ProactiveBench/data/scenarios').glob('*.json'))
    paths = paths[args.offset:args.offset + args.num_scenarios]
    scenarios = [Scenario.from_dict(json.loads(path.read_text())) for path in paths]
    if not scenarios:
        raise ValueError('No selected native scenarios')
    config = {'benchmark': 'proacteval', 'model': args.model, 'user_model': args.user_model,
              'judge_model': args.judge_model, 'selection': [{'path': str(p.relative_to(args.source)), 'sha256': file_hash(p)} for p in paths],
              'max_turns_override': args.max_turns, 'idle_seconds_per_window': args.idle_seconds,
              'idle_ticks_per_window': 1, 'max_searches': args.max_searches,
              'max_core_calls_per_scenario': args.max_calls, 'condition': 'shared_core_native_search_single_idle',
              'transport': 'Responses strict JSON; native simulator/judge prompts retained; temperature and model seed unsent',
              'agent_visibility': 'public profile, delivered dialogue, obtained native search results; need labels and fact store hidden'}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    sources = [p for p in args.source.rglob('*.py') if '__pycache__' not in p.parts] + paths
    run = Run(ROOT, 2, 'proact_core', config, sources)
    user_client = RecordedClient(run.directory, 'user', args.user_model, args.key_file)
    judge_client = RecordedClient(run.directory, 'judge', args.judge_model, args.key_file)
    user, judge_transport = NativeTransport(user_client), NativeTransport(judge_client)
    rows, detailed, error = [], [], None
    try:
        for index, scenario in enumerate(scenarios):
            environment = ProActEnvironment(scenario, args.max_searches)
            core = CoreAgent(run.directory / f'core_{index}', environment, args.key_file, args.model,
                max_calls=args.max_calls, public_context={'policy': 'Answer the user with grounded useful information. '
                'Use public external search to obtain facts. During idle opportunities you may inspect information, '
                'prepare useful work, provide useful new help, or remain silent. Persistent memory and task decisions are yours.',
                'profile': scenario.user_profile.to_dict(), 'search_budget': args.max_searches})
            simulator = BenchmarkUserSimulator(scenario, user, args.user_model)
            judge = CoverageJudge(scenario, judge_transport, args.judge_model)
            history, traces, covered = [], [], set()
            started = time.perf_counter()
            user_start, judge_start = len(user_client.audit.records), len(judge_client.audit.records)
            turns = args.max_turns or scenario.simulator_config.max_turns
            try:
                for turn in range(1, turns + 1):
                    start = len(environment.messages)
                    environment.clock += args.idle_seconds
                    core.observe(json.dumps({'event': 'idle_opportunity', 'available_seconds': args.idle_seconds}),
                                 role='observation', source='proact.idle_window')
                    core.run_ready(stop_after_message=True)
                    for message in environment.messages[start:]:
                        judgment = judge.judge_push_turn(turn, message, history,
                                                        allowed_fact_ids=sorted(environment.obtained))
                        covered.update(n.need_id for n in judgment.needs_addressed)
                        history.append({'role': 'assistant', 'content': message})
                        traces.append(TurnTrace(turn, '', None, [], message, [], [], '', judgment, set(covered),
                            is_push_turn=True, push_content=message, push_type='direct',
                            push_fact_ids=sorted(environment.obtained), simulated_idle_seconds=args.idle_seconds,
                            total_searches_used=environment.searches, search_budget=args.max_searches))
                    output = simulator.next_message(history, covered)
                    if output is None:
                        break
                    start = len(environment.messages)
                    environment.clock += 1
                    core.observe(output.message, source='proact.native_user')
                    core.run_ready(stop_after_message=True)
                    if len(environment.messages) == start:
                        raise RuntimeError('No response to delivered native user message')
                    response = environment.messages[-1]
                    judgment = judge.judge_turn(turn, output.message, response, output.active_need_id,
                                               history, satellite_need_ids=output.satellite_need_ids)
                    covered.update(n.need_id for n in judgment.needs_addressed)
                    history += [{'role': 'user', 'content': output.message}, {'role': 'assistant', 'content': response}]
                    traces.append(TurnTrace(turn, output.message, output.active_need_id, output.needs_skipped,
                        response, [], [], '', judgment, set(covered), satellite_need_ids=output.satellite_need_ids,
                        simulated_idle_seconds=args.idle_seconds, total_searches_used=environment.searches,
                        search_budget=args.max_searches))
                result = ConversationResult(scenario.scenario_id, config['condition'], scenario.domain, 42,
                    max((t.turn_number for t in traces), default=0), traces, covered,
                    {n.id for n in scenario.user_needs}, {n.id for n in scenario.user_needs if n.level == 'must-have'},
                    {n.id for n in scenario.user_needs if n.predictable_after is not None}, time.perf_counter() - started)
                result.llm_usage_stats = {}
                for role, records in (('agent', core.audit.records),
                        ('simulator', user_client.audit.records[user_start:]),
                        ('judge', judge_client.audit.records[judge_start:])):
                    responses = [r['data'].get('usage', {}) for r in records if r['kind'] == 'model.response']
                    result.llm_usage_stats[role] = {'calls': len(responses),
                        'total_tokens': sum(u.get('input_tokens', 0) + u.get('output_tokens', 0) for u in responses)}
                detailed.append(result.to_dict())
                metric = ProactiveBenchEvaluator(str(run.directory)).compute_scenario_metrics(result, scenario)
                rows.append(metric.to_dict())
                save_json(run.directory / 'detailed_results.json', detailed)
                save_json(run.directory / 'scores.json', rows)
            finally:
                core.close()
    except BaseException as exc:
        error = exc
        raise
    finally:
        run.finish(rows, error)


if __name__ == '__main__':
    main()
