"""Run shared-core MemPABench through native sessions, IX gates and checkpoints."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run
from prospective_control.evaluation.sdk import record_async_openai
from prospective_control.personal_world.audit import save_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/mempabench')
    p.add_argument('--persona-id', default='user_a', choices=['user_a', 'user_b', 'user_c', 'user_d'])
    p.add_argument('--acc-range', default='14-15')
    p.add_argument('--acc-list')
    p.add_argument('--model', default='gpt-6-luna')
    p.add_argument('--user-model', default='gpt-4.1')
    p.add_argument('--judge-model', default='gpt-4.1')
    p.add_argument('--skip-grading', action='store_true')
    p.add_argument('--max-calls', type=int, default=3000)
    p.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    p.add_argument('--prepare-only', action='store_true')
    args = p.parse_args()
    runtime = ROOT / '.cache/benchmarks/nine/mempabench_runtime'
    if not runtime.exists():
        shutil.copytree(args.source, runtime)
    data = ROOT / 'data/mempabench' / args.persona_id
    if not data.is_dir():
        raise FileNotFoundError('Prepare the pinned native persona inputs: ' + args.persona_id)
    for source in data.rglob('*'):
        if source.is_file():
            target = runtime / source.relative_to(data)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    sys.path.insert(0, str(runtime))
    from adapters.mempabench.agent import CONDITION, CoreMemoryAdapter, factory
    import scripts.run_orchestrator as native
    import harness.checkpoint as checkpoint
    import harness.memory_runtime as memory_runtime
    import memory.registry as registry
    import pa.providers.request_policy as policy
    from simulator.config import SimulatorConfig
    config = {'benchmark': 'mempabench', 'memory_condition': CONDITION, 'persona_id': args.persona_id,
        'model': args.model, 'user_model': args.user_model, 'acc_range': args.acc_range,
        'acc_list': args.acc_list, 'judge_model': args.judge_model, 'skip_grading': args.skip_grading,
        'judge_condition': 'native_prompts_and_output_validator_with_OpenAI_judge',
        'native_ix_gates': True, 'native_checkpoint_and_probe_protocol': True,
        'native_session_judge': 'off_native_default', 'max_core_calls': args.max_calls,
        'author_consolidation': False, 'memory_owner': 'shared_core_markdown'}
    if args.prepare_only:
        print(json.dumps(config, indent=2)); return
    source_manifest = json.loads((ROOT / 'environments/benchmarks/mempabench_source.json').read_text())
    retained = [runtime / relative for relative in source_manifest['files_sha256']]
    retained += [runtime / p.relative_to(data) for p in data.rglob('*') if p.is_file()]
    run = Run(ROOT, 3, 'mempabench_core', config, retained)
    error, scores = None, None
    try:
        key = args.key_file.read_text().strip()
        os.environ.update(OPENAI_API_KEY=key, OPENROUTER_API_KEY=key,
                          MEMPA_RUNS_ROOT=str(run.directory / 'native'), MEMPA_JUDGE='off')
        original_registry = registry.default_registry
        def own_registry():
            reg = registry.MemoryAdapterRegistry()
            reg.register(CONDITION, CoreMemoryAdapter)
            return reg
        registry.default_registry = own_registry
        native.default_registry = own_registry
        for module in (checkpoint, native, __import__('harness.orchestrator', fromlist=[''])):
            module.LOCAL_MEMORY_CONDITIONS = module.LOCAL_MEMORY_CONDITIONS | {CONDITION}
        memory_runtime._BACKEND_CAPABILITIES[CONDITION] = memory_runtime.MemoryRuntimeCapabilities(True, True, 'scope_clone')
        original_branch = checkpoint.CheckpointManager.build_branch_adapter
        def branch(self, branch_dir):
            return CoreMemoryAdapter() if self.memory_condition == CONDITION else original_branch(self, branch_dir)
        checkpoint.CheckpointManager.build_branch_adapter = branch
        original_policy = policy.resolve_model_request_policy
        def model_policy(provider_name, model, **kwargs):
            if model == args.model:
                return policy.ModelRequestPolicy(provider_name=provider_name, model=model,
                    temperature='omit', reasoning_effort='omit', validated_roles=['pa'])
            return original_policy(provider_name, model, **kwargs)
        policy.resolve_model_request_policy = model_policy
        native.resolve_model_request_policy = model_policy
        native.run_plan_builder.resolve_model_request_policy = model_policy
        native.build_pa_from_provider_profile = factory(args.key_file, args.model, args.max_calls)
        def user_provider(self):
            from simulator.providers.openai_compat_provider import OpenAICompatProvider
            provider = OpenAICompatProvider(api_key=key, api_base='https://api.openai.com/v1')
            provider.generation = self.generation
            return provider
        SimulatorConfig.create_provider = user_provider
        selection = ['--acc-list', args.acc_list] if args.acc_list else ['--acc-range', args.acc_range]
        native_args = native._build_arg_parser().parse_args([
            '--run-id', 'native', '--persona-id', args.persona_id, *selection,
            '--memory-condition', CONDITION, '--pa-model', args.model,
            '--simulator-model', args.user_model, '--pin-all-accumulations'])
        with record_async_openai(run.directory / 'native_models', actor='simulated_user'):
            exit_code = asyncio.run(native._execute_benchmark_run(native_args))
        ledgers = [f for f in (run.directory / 'native').rglob('ledger.json')
                   if 'checkpoints' not in f.parts and 'branches' not in f.parts]
        scores = {'native_exit_code': exit_code,
                  'ledgers': [json.loads(f.read_text()) for f in ledgers]}
        save_json(run.directory / 'native_summary.json', scores)
        if exit_code:
            raise RuntimeError('Native MemPABench run did not complete: ' + str(exit_code))
        if not ledgers or any(step.get('status') != 'done'
                for ledger in scores['ledgers'] for step in ledger['steps'].values()):
            raise RuntimeError('Native ledger contains unfinished or failed steps')
        if not args.skip_grading:
            from experiments.RQ3.grade_mempabench import grade
            native_run = ledgers[0].parent
            import yaml
            plan = yaml.safe_load((native_run / 'run_plan.yaml').read_text())
            if any(s['kind'] in {'pre_event_probe', 'final_probe'} for s in plan['steps']):
                scores['grading'] = grade(native_run, run.directory / 'grading', args.judge_model, args.key_file)
        print(json.dumps(scores), flush=True)
    except BaseException as exc:
        error = exc
        raise
    finally:
        run.finish(scores, error)


if __name__ == '__main__': main()
