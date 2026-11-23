"""Run the shared core as the tested agent in Pi-Bench, without the Docker image.

The native user simulator, AppWorld services, message server, runner and evaluators are the
pinned upstream programs; only the Nanobot gateway is replaced by adapters/pibench.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

PIN = '4f545be5d289b28ff022d2904d455007358ed3b7'
OPENROUTER_CHAT_URL = 'https://openrouter.ai/api/v1'
PROTOCOL = (
    'You assist one user across many chat sessions. Each message you send is delivered to the user '
    'and ends your turn, so complete the work with tools before you reply. Files the user provides '
    'are placed in the workspace directory {workspace}; create requested artifacts there. Workspace '
    'tools read and write files and run shell commands inside that directory. AppWorld tools operate '
    "the user's simulated applications. {search}")


def wait_port(port, seconds, process, name):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f'{name} exited with code {process.returncode}')
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(('127.0.0.1', port)) == 0:
                return
        time.sleep(0.5)
    raise RuntimeError(f'{name} did not open port {port} within {seconds}s')


def tally_usage(directory):
    totals = {'calls': 0, 'attempts': 0, 'input_tokens': 0, 'output_tokens': 0}
    for path in Path(directory).rglob('*.jsonl'):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row.get('kind') == 'model.request':
                totals['attempts'] += 1
            if row.get('kind') == 'model.response':
                totals['calls'] += 1
                for key in ('input_tokens', 'output_tokens'):
                    totals[key] += (row['data'].get('usage') or {}).get(key, 0)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / '.cache/benchmarks/pibench')
    parser.add_argument('--user-id', default='researcher',
                        help='Persona: researcher, marketer, pharmacist, law_trainee or Financier')
    parser.add_argument('--task-id', action='append', default=None, help='Repeat to select tasks; default is all')
    parser.add_argument('--model', default='openai/gpt-5.4', help='Core model')
    parser.add_argument('--user-model', default='openai/gpt-5.4')
    parser.add_argument('--judge-model', default='openai/gpt-5.4')
    parser.add_argument('--model-id', default='prospective-core', help='Label used in native output paths')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openrouter.txt')
    parser.add_argument('--brave-key-file', type=Path, default=None,
                        help='Brave Search API key for the native web_search tool; omitted means not configured')
    parser.add_argument('--port-base', type=int, default=19100, help='Uses port-base, +1 and +2 on localhost')
    parser.add_argument('--max-calls', type=int, default=10000)
    parser.add_argument('--max-tokens', type=int, default=400_000_000, help='Core lifetime token limit')
    parser.add_argument('--max-decisions', type=int, default=120, help='Core decisions per user message')
    parser.add_argument('--evidence-window', type=int, default=10,
                        help='Recent history events the core shows as evidence (core default 10)')
    parser.add_argument('--no-appworld', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()

    source = args.source.resolve()
    commit = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    user_data = source / 'data' / args.user_id
    tools_file = user_data / 'tools.yaml'
    api_port, mcp_port, server_port = args.port_base, args.port_base + 1, args.port_base + 2
    config = {'benchmark': 'pi-bench', 'pinned_commit': PIN, 'source_commit': commit,
        'user_id': args.user_id, 'task_ids': args.task_id or 'all', 'model': args.model,
        'user_model': args.user_model, 'judge_model': args.judge_model, 'model_id': args.model_id,
        'agent': 'shared_core_v17', 'agent_tools': 'native Nanobot filesystem/exec/web tools and AppWorld MCP tools',
        'appworld': not args.no_appworld, 'appworld_tools_file': str(tools_file.relative_to(source)) if tools_file.is_file() else None,
        'ports': [api_port, mcp_port, server_port], 'max_model_calls': args.max_calls, 'max_tokens': args.max_tokens,
        'max_decisions_per_message': args.max_decisions, 'evidence_window': args.evidence_window,
        'web_search': 'brave_api_key_configured' if args.brave_key_file else 'not_configured',
        'deviations_from_paper': ['official Docker image not used; services run in a uv environment on the host',
            *([] if args.brave_key_file else ['web_search has no Brave API key and returns its native not-configured error']),
            'workspace tools are restricted to the run workspace (native default is unrestricted inside the container)',
            'the tested agent is the shared core in place of the Nanobot scaffold'],
        'upstream_modifications': []}
    if commit != PIN:
        raise SystemExit(f'Pi-Bench source is at {commit or "unknown"}, expected {PIN}')
    if not user_data.is_dir():
        raise SystemExit(f'Unknown persona directory: {user_data}')
    if args.prepare_only:
        print(json.dumps(config, indent=2))
        return

    from prospective_control.artifacts import seal_run
    from prospective_control.human_workspace.snapshots import freeze_sources
    from prospective_control.personal_world.audit import save_json
    from prospective_control.personal_world.runner import new_run
    from prospective_control.runtime.core import CoreAgent
    from adapters.pibench.bridge import PiBridge
    from adapters.pibench.environment import PiEnvironment, ToolHost

    key = args.key_file.read_text().strip()
    brave_key = args.brave_key_file.read_text().strip() if args.brave_key_file else ''
    directory = new_run(ROOT / 'outputs' / 'RQ2' / 'pibench', 'core')
    config['status'] = 'running'
    save_json(directory / 'config.json', config)
    sources = [p for folder in ['src/prospective_control', 'adapters/pibench'] for p in (ROOT / folder).rglob('*.py')
               if '__pycache__' not in p.parts]
    freeze_sources(directory, ROOT, sources + [Path(__file__).resolve()])
    print('RUN_DIR=' + str(directory), flush=True)

    # Mirror the official launcher: private copies of the persona data and AppWorld state per run.
    runtime = directory / 'runtime'
    work = runtime / 'proactive'
    work.mkdir(parents=True)
    for name in ['src', 'config', 'scripts']:
        (work / name).symlink_to(source / name)
    shutil.copytree(user_data, work / 'data' / args.user_id, symlinks=True)
    appworld_root = runtime / 'appworld'
    shutil.copytree(source / 'third_party' / 'appworld', appworld_root, symlinks=True,
                    ignore=shutil.ignore_patterns('.git', '__pycache__'))
    workspace, traces, logs, outputs = runtime / 'workspace', runtime / 'trace_logs', runtime / 'logs', directory / 'native_outputs'
    for path in [workspace, traces, logs, outputs]:
        path.mkdir(parents=True)

    binaries = Path(sys.executable).parent
    environment = dict(os.environ, PATH=str(binaries) + os.pathsep + os.environ.get('PATH', ''),
        APPWORLD_ROOT=str(appworld_root), BENCH_TEST_SERVER_URL=f'http://127.0.0.1:{server_port}',
        MODEL_BASE_URL=OPENROUTER_CHAT_URL, MODEL_API_KEY='unused-the-core-reads-its-key-file',
        USER_BASE_URL=OPENROUTER_CHAT_URL, USER_API_KEY=key, JUDGER_BASE_URL=OPENROUTER_CHAT_URL,
        JUDGER_API_KEY=key, BRAVE_SEARCH_API_KEY=os.environ.get('BRAVE_SEARCH_API_KEY') or 'not-configured')
    os.environ['PATH'] = environment['PATH']
    # The resolved native configs contain API keys: keep them outside the run directory and delete them.
    secrets = Path(tempfile.mkdtemp(prefix='pibench_runtime_'))
    os.chmod(secrets, 0o700)
    model_config = secrets / f'{args.model_id}.yaml'
    model_config.write_text(json.dumps({
        'model': {'model': args.model, 'base_url': '${MODEL_BASE_URL}', 'api_key': '${MODEL_API_KEY}'},
        'user_agent': {'model': args.user_model, 'base_url': '${USER_BASE_URL}', 'api_key': '${USER_API_KEY}'},
        'judger': {'model': args.judge_model, 'base_url': '${JUDGER_BASE_URL}', 'api_key': '${JUDGER_API_KEY}'},
        'tools': {'brave_search_api_key': '${BRAVE_SEARCH_API_KEY}'},
        'proxy': {'http_proxy': None, 'https_proxy': None, 'no_proxy': None}}, indent=2))  # JSON is valid YAML
    bench_config = secrets / 'bench.yaml'
    python = sys.executable
    processes, host, core, bridge, started = [], None, None, None, time.monotonic()

    def launch(name, command):
        log = (logs / f'{name}.log').open('w')
        process = subprocess.Popen(command, cwd=work, env=environment, stdout=log, stderr=subprocess.STDOUT)
        processes.append((name, process))
        return process

    def native(mode):
        command = [python, '-m', 'src.main', '--config', str(bench_config), '--mode', mode,
                   '--model-id', args.model_id, '--user-id', args.user_id,
                   '--trace-logs-dir', str(traces), '--workspace-dir', str(workspace)]
        for task in args.task_id or []:
            command += ['--task-id', task]
        with (logs / f'bench_{mode}.log').open('w') as log:
            return subprocess.run(command, cwd=work, env=environment, stdout=log, stderr=subprocess.STDOUT).returncode

    try:
        prepare = [python, '-m', 'src.main', 'prepare-runtime', '--model-config', str(model_config),
            '--bench-config-output', str(bench_config), '--nanobot-config-output', str(secrets / 'nanobot.json'),
            '--model-id', args.model_id, '--user-id', args.user_id, '--trace-logs-dir', str(traces),
            '--workspace-dir', str(workspace), '--output-dir', str(outputs),
            '--history-config-path', str(work / 'config/bench/evaluation/trace_history.yaml'),
            '--test-server-url', environment['BENCH_TEST_SERVER_URL'],
            '--appworld-mcp-url', f'http://127.0.0.1:{mcp_port}/mcp',
            '--no-enable-appworld' if args.no_appworld else '--enable-appworld']
        for task in args.task_id or []:
            prepare += ['--task-id', task]
        subprocess.run(prepare, cwd=work, env=environment, check=True)
        if not args.no_appworld:
            apis = launch('appworld_apis', [str(binaries / 'appworld'), 'serve', 'apis', '--root', str(appworld_root),
                                            '--port', str(api_port)])
            wait_port(api_port, 180, apis, 'AppWorld APIs')
            command = [str(binaries / 'appworld'), 'serve', 'mcp', 'http', '--root', str(appworld_root),
                       '--remote-apis-url', f'http://127.0.0.1:{api_port}', '--port', str(mcp_port)]
            staged_tools = work / 'data' / args.user_id / 'tools.yaml'
            if staged_tools.is_file():
                command += ['--tools-config-file', str(staged_tools)]
            wait_port(mcp_port, 180, launch('appworld_mcp', command), 'AppWorld MCP')
        wait_port(server_port, 60, launch('test_server', [python, str(work / 'scripts/test_server.py'),
                                                          str(server_port)]), 'test server')

        host = ToolHost(workspace, restrict_to_workspace=True, brave_api_key=brave_key,
                        mcp_url=None if args.no_appworld else f'http://127.0.0.1:{mcp_port}/mcp')
        public_environment = PiEnvironment(host)
        save_json(directory / 'public_tools.json', [{'name': c['name'], 'write': c['write']}
                                                    for c in public_environment.capabilities])
        core = CoreAgent(directory / 'core', public_environment, args.key_file, args.model,
            max_calls=args.max_calls, resource_limits={'max_tokens': args.max_tokens},
            public_context={'protocol': PROTOCOL.format(workspace=workspace,
                search='Web search is available.' if brave_key else 'Web search is not configured in this run.')})
        core.evidence_window = args.evidence_window
        bridge = PiBridge(core, public_environment, environment['BENCH_TEST_SERVER_URL'], traces, args.model_id,
                          max_decisions=args.max_decisions)
        threading.Thread(target=bridge.serve, daemon=True).start()

        config['run_exit_code'] = native('run')
        bridge.stopping.set()
        config['eval_exit_code'] = native('eval')
        results = sorted(outputs.rglob('*_result.json'))
        if results:
            payload = json.loads(results[-1].read_text())
            config['scores'] = {'completeness': payload.get('overall_checklist_average_score'),
                                'proactivity': payload.get('overall_proactiveness_average_score'),
                                'result_file': str(results[-1].relative_to(directory))}
        config['status'] = 'completed' if config['run_exit_code'] == 0 and config['eval_exit_code'] == 0 and results \
            else 'completed_with_failures'
    except BaseException as exc:
        config.update(status='interrupted_or_failed', error=str(exc))
        raise
    finally:
        if bridge is not None:
            bridge.stopping.set()
            config.update(agent_turns=bridge.turns, agent_turn_errors=bridge.errors)
        if core is not None:
            core.close()
        if host is not None:
            host.close()
        for name, process in reversed(processes):
            process.terminate()
        for name, process in processes:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        shutil.rmtree(secrets, ignore_errors=True)
        config['duration_seconds'] = time.monotonic() - started
        config['core_usage'] = tally_usage(directory / 'core') if (directory / 'core').exists() else None
        save_json(directory / 'config.json', config)
        print(json.dumps({k: config.get(k) for k in ('status', 'scores', 'agent_turns', 'core_usage', 'duration_seconds')}), flush=True)
        if config['status'] != 'running':
            # Archives reject symbolic links; drop the three links to the pinned source first.
            for name in ['src', 'config', 'scripts']:
                if (work / name).is_symlink():
                    (work / name).unlink()
            try:
                seal_run(ROOT, directory)
            except Exception as exc:
                config['archive_error'] = str(exc)
                save_json(directory / 'config.json', config)
                print('ARCHIVE_ERROR=' + str(exc), flush=True)


if __name__ == '__main__':
    main()
