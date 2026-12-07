"""Run official Pi-Bench users, AppWorld tools and checklist/proactivity grading."""
import argparse
import asyncio
from dataclasses import asdict
import json
import subprocess
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run
from prospective_control.personal_world.audit import Audit, save_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/nine/pibench')
    p.add_argument('--user', default='researcher')
    p.add_argument('--tasks', nargs='+', default=['researcher_task_012'])
    p.add_argument('--model', default='gpt-6-luna')
    p.add_argument('--native-model', default='gpt-4.1')
    p.add_argument('--max-calls', type=int, default=300)
    p.add_argument('--context-budget-tokens', type=int, default=64000)
    p.add_argument('--max-turns', type=int, default=30)
    p.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    p.add_argument('--prepare-only', action='store_true')
    args = p.parse_args()
    sys.path.insert(0, str(args.source))
    from src.user_agent.user_agent import UserAgent
    from src.runner.runner import BenchmarkRunner
    from src.llm.llm_client import LLMClient
    from src.evaluation.runner import TraceEvaluationRunner
    from adapters.pibench.environment import DockerEnvironment, IMAGE
    from adapters.pibench.channel import CoreChannel
    config = {'benchmark': 'pi-bench', 'model': args.model, 'native_user_and_judge': args.native_model,
        'user': args.user, 'tasks': args.tasks, 'image': IMAGE, 'max_core_calls': args.max_calls,
        'max_user_turns': args.max_turns, 'context_budget_tokens': args.context_budget_tokens, 'tool_runtime': 'native_nanobot_tools_and_AppWorld_MCP',
        'web_search': 'native_BRAVE_API_KEY_absent; public_web_fetch_available'}
    if args.prepare_only:
        task_root = args.source / 'data' / args.user / 'tasks'
        missing = [task for task in args.tasks if not (task_root / task / 'task.yaml').is_file()]
        if missing:
            p.error(f'Missing pinned Pi-Bench tasks: {missing}')
        image = subprocess.run(['docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}'],
                               capture_output=True, text=True)
        if image.returncode:
            p.error(f'Pi-Bench requires Docker and the pinned image. Pull it with '
                    f'docker pull --platform linux/amd64 {IMAGE} ({image.stderr.strip()})')
        config['image_id'] = image.stdout.strip()
        print(json.dumps(config, indent=2)); return
    paths = [f for f in args.source.rglob('*') if f.is_file() and '__pycache__' not in f.parts]
    run = Run(ROOT, 2, 'pibench_core', config, paths)
    environment, channel, scores, error = None, None, None, None
    try:
        class RecordedLLM(LLMClient):
            def __init__(self, actor):
                super().__init__(model=args.native_model, base_url='https://api.openai.com/v1',
                    api_key=args.key_file.read_text().strip(), temperature=0., max_retries=1,
                    request_timeout=120)
                self.actor, self.audit = actor, Audit(run.directory / (actor + '.jsonl'))
            def _post_json(self, url, payload, headers):
                event = self.audit.append(self.actor, 'model.request', {'endpoint': url, 'request': payload})
                try:
                    result = super()._post_json(url, payload, headers)
                    usage = result.get('usage', {})
                    self.audit.append(self.actor, 'model.response', {'raw_response': result,
                        'usage': {'input_tokens': usage.get('prompt_tokens', 0),
                                  'output_tokens': usage.get('completion_tokens', 0)}}, (event,))
                    return result
                except BaseException as exc:
                    self.audit.append(self.actor, 'model.failure', {'error': str(exc)}, (event,))
                    raise
        workspace = run.directory / 'public_workspace'
        environment = DockerEnvironment(run.directory / 'docker', workspace,
            args.source / 'data' / args.user / 'tools.yaml', ROOT / 'adapters/pibench/container_tools.py')
        environment.start()
        native_output, trace_logs = run.directory / 'native', run.directory / 'native_trace_logs'
        channel = CoreChannel(run.directory / 'core', environment, args.key_file, args.model,
                              trace_logs, args.user, args.max_calls, args.context_budget_tokens)
        history_config = args.source / 'config/bench/evaluation/trace_history.yaml'
        user = UserAgent(str(args.source / 'data' / args.user), RecordedLLM('simulated_user'),
            task_ids=args.tasks, output_root=str(native_output), model_id=args.model,
            workspace_dir=workspace, history_config_path=history_config, intent_parse_retries=3)
        async def execute():
            result = await BenchmarkRunner(channel, user, max_turns=args.max_turns, turn_timeout=240).run()
            save_json(run.directory / 'native_run.json', asdict(result))
            if any(t.status in {'ERROR', 'TIMEOUT'} for t in result.tasks):
                raise RuntimeError('Native Pi-Bench task transport failed')
            evaluation = await TraceEvaluationRunner(model_id=args.model, user_id=args.user,
                logs_dir=trace_logs, workspace_dir=workspace, config_path=history_config,
                output_dir=native_output, scoring='both', llm_client=RecordedLLM('judge'),
                task_ids=args.tasks, data_root=args.source / 'data').run()
            if evaluation.checklist_evaluated_tasks == 0:
                raise RuntimeError('Selection has no scored checklist tasks; select a native scored task or its full dependency chain')
            return {'run': asdict(result), 'evaluation': asdict(evaluation)}
        scores = asyncio.run(execute())
        print(json.dumps(scores, default=str), flush=True)
    except BaseException as exc:
        error = exc
        raise
    finally:
        if channel: channel.core.close()
        if environment: environment.close()
        run.finish(json.loads(json.dumps(scores, default=str)) if scores else None, error)


if __name__ == '__main__': main()
