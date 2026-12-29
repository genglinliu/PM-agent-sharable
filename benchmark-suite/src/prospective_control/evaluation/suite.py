"""Versioned manifest and resumable campaign orchestration for native runners."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import os
import random
import re
import signal
import subprocess
import time

from prospective_control.evaluation.runs import file_hash
from prospective_control.evaluation.suite_results import read_json, read_native_result, render_report
from prospective_control.personal_world.audit import digest, save_json

LAUNCHER = 'experiments/RQ1/run_benchmark.sh'
CODES = {'pmbench', 'tau2', 'gaia2', 'vibelifebench', 'halo', 'proact',
         'pibench', 'mempabench', 'dcbench', 'vitabench', 'jarvisbench'}
SUCCESS = {'scored', 'unscored'}
FIRST_SCORED = 'first_scored_per_benchmark'


def make_plan(root, manifest, model, only=(), *, samples_per_benchmark=None, sampling_seed=None):
    data = read_json(manifest)
    if data['schema_version'] != 1:
        raise ValueError('Unsupported suite manifest version')
    entries = {}
    for entry in data['entries']:
        name = entry['id']
        benchmark = entry.get('benchmark', name)
        output = Path(entry['native_output'])
        args = entry['args']
        if (benchmark not in CODES or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', name) or name in entries or entry['rq'] not in {1, 2, 3}
                or len(output.parts) != 3 or output.parts[:2] != ('outputs', f'RQ{entry["rq"]}')
                or '..' in output.parts or not isinstance(args, list)
                or any(not isinstance(arg, str) for arg in args)
                or any(arg.split('=', 1)[0] in {'--model', '--key-file', '--prepare-only', '--worker-spec',
                                             '--episode-job', '--resume-from', '--skip-grading'} for arg in args)):
            raise ValueError(f'Invalid native runner entry {name}')
        entries[name] = entry
    if (not entries or set(only) - (entries.keys() | {entry.get('benchmark', name) for name, entry in entries.items()})
            or len(set(only)) != len(only)):
        raise ValueError('Select unique benchmark IDs listed in the manifest')
    chosen = [entry for name, entry in entries.items() if not only or name in only or entry.get('benchmark', name) in only]
    plan = {'profile': data['profile'], 'model': model or data['model'],
            'manifest_sha256': file_hash(manifest), 'entries': chosen}
    if 'completion_goal' in data:
        timeout = data.get('attempt_timeout_seconds')
        if (data['completion_goal'] != FIRST_SCORED or type(timeout) is not int or timeout < 1):
            raise ValueError('First-scored campaigns require a positive attempt timeout')
        plan.update(completion_goal=FIRST_SCORED, attempt_timeout_seconds=timeout)
    if samples_per_benchmark is not None or sampling_seed is not None:
        if plan.get('completion_goal') != FIRST_SCORED:
            raise ValueError('Sampling options require a candidate-pool manifest')
        target = 1 if samples_per_benchmark is None else samples_per_benchmark
        available = Counter(entry.get('benchmark', entry['id']) for entry in chosen)
        if target < 1 or any(count < target for count in available.values()):
            raise ValueError('Requested sample count must fit every selected benchmark candidate pool')
        plan['samples_per_benchmark'] = target
        if sampling_seed is not None:
            random.Random(sampling_seed).shuffle(chosen)
            plan['sampling_seed'] = sampling_seed
    return plan


def campaign_sources(root):
    paths = [p for folder in ('src/prospective_control', 'adapters', 'experiments/RQ1',
                             'experiments/RQ2', 'experiments/RQ3', 'environments')
             for p in (root / folder).rglob('*')
             if p.is_file() and p.suffix in {'.py', '.sh', '.json', '.txt', '.patch', '.yaml', '.toml'}
             and '__pycache__' not in p.parts]
    return sorted(paths)


def source_fingerprint(root, paths):
    return digest({str(path.relative_to(root)): file_hash(path) for path in paths})


def runner_command(entry, model, *, key_file=None, prepare=False):
    args = ['bash', LAUNCHER, entry.get('benchmark', entry['id']), *entry['args'], '--model', model]
    return [*args, '--prepare-only'] if prepare else [*args, '--key-file', str(key_file)]


def now():
    return datetime.now(timezone.utc).isoformat()


def announced_run(log_path, expected_folder):
    if not log_path.is_file():
        return None
    with log_path.open(errors='replace') as stream:
        receipts = {line.partition('=')[2].strip() for line in stream if line.startswith('RUN_DIR=')}
    if not receipts:
        return None
    if len(receipts) != 1:
        raise ValueError('Expected exactly one native run directory receipt')
    directory = Path(receipts.pop()).resolve()
    if directory.parent != expected_folder.resolve() or not directory.is_dir():
        raise ValueError('Native run directory is outside the configured output folder or absent')
    return directory


def stop_processes(processes):
    for process in processes:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 15
    for process in processes:
        try:
            process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


class Campaign:
    def __init__(self, root, directory, plan, mode, lock_fd, fingerprint):
        self.root, self.directory, self.lock_fd = root, directory, lock_fd
        self.path = directory / 'campaign.json'
        self.state = read_json(self.path)
        self.plan, self.mode = plan, mode
        self.first_scored = mode == 'run' and plan.get('completion_goal') == FIRST_SCORED
        self.samples_per_benchmark = plan.get('samples_per_benchmark', 1)
        if self.state is None:
            self.state = {'schema_version': 1, 'mode': mode, **plan, 'source_sha256': fingerprint,
                          'created_at': now(), 'status': 'pending', 'benchmarks': {
                entry['id']: {'rq': entry['rq'], 'name': entry['name'], 'scope': entry['scope'],
                              'benchmark_id': entry.get('benchmark', entry['id']),
                              'status': 'pending', 'preflight': [], 'attempts': []}
                for entry in plan['entries']}}
        elif (any(self.state.get(key) != value for key, value in plan.items())
              or self.state.get('mode') != mode or self.state.get('source_sha256') != fingerprint):
            raise ValueError('Saved campaign has a different manifest, model, selection, mode or source fingerprint')

    def save(self):
        current = self.state['benchmarks']
        self.state['updated_at'] = now()
        self.state['counts'] = dict(sorted(Counter(row['status'] for row in current.values()).items()))
        summary = {
            key: self.state[key] for key in ('schema_version', 'mode', 'profile', 'model',
                                             'status', 'counts', 'benchmarks')}
        if self.first_scored:
            scored = self.scored_entries()
            summary['scored_entries'] = self.state['scored_entries'] = scored
            summary['coverage'] = self.state['coverage'] = self.coverage(scored)
            summary['samples_per_benchmark'] = self.samples_per_benchmark
        save_json(self.path, self.state)
        save_json(self.directory / 'summary.json', summary)
        render_report(self.directory, self.root, self.state)

    def scored_entries(self):
        scored = {}
        for name, row in self.state['benchmarks'].items():
            entries = scored.setdefault(row['benchmark_id'], [])
            if row['status'] == 'scored':
                entries.append(name)
        return scored

    def coverage(self, scored=None):
        if scored is None:
            scored = self.scored_entries()
        return {group: entries[-1] if len(entries) >= self.samples_per_benchmark else None
                for group, entries in scored.items()}

    def launch(self, command, logfile):
        with logfile.open('xb') as log:
            return subprocess.Popen(command, cwd=self.root, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True, pass_fds=(self.lock_fd,))

    def prepare(self, entry):
        row = self.state['benchmarks'][entry['id']]
        checks = row['preflight']
        log = self.directory / f'{entry["id"]}.prepare.{len(checks) + 1}.log'
        check = {'log': str(log.relative_to(self.root)), 'started_at': now()}
        checks.append(check)
        row['links'] = {'Preflight log': check['log']}
        row['status'] = 'preparing'
        self.save()
        try:
            process = self.launch(runner_command(entry, self.plan['model'], prepare=True), log)
        except OSError as exc:
            check.update(exit_code=None, error=str(exc))
        else:
            try:
                check['exit_code'] = process.wait(timeout=self.plan.get('attempt_timeout_seconds'))
            except subprocess.TimeoutExpired:
                stop_processes([process])
                check.update(exit_code=process.returncode or 1, error='Native preflight timed out')
            except BaseException:
                stop_processes([process])
                check['exit_code'] = process.returncode
                raise
        finally:
            check['finished_at'] = now()
            row['status'] = 'prepared' if check.get('exit_code') == 0 else 'setup_failed'
            self.save()
        print(f'{entry["id"]}: {row["status"]}', flush=True)

    def finish_attempt(self, entry, exit_code, error=None):
        row = self.state['benchmarks'][entry['id']]
        attempt = row['attempts'][-1]
        attempt.update(exit_code=exit_code, finished_at=now())
        try:
            native = announced_run(self.root / attempt['log'], self.root / entry['native_output'])
            result = read_native_result(entry, native, self.root, exit_code)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            result = {'status': 'failed', 'error': f'Could not read native results: {exc}'}
        if self.first_scored and result['status'] == 'scored' and 'Evidence and restoration' not in result['links']:
            result.update(status='failed', error='Native run did not retain a restoration manifest')
        if error:
            result.update(status='failed', error=error)
        result['links'] = {**result.get('links', {}), 'Runner log': attempt['log']}
        for field in ('status', 'error', 'run_directory', 'native_status', 'native_evaluation_status',
                      'native_exit_code', 'duration_seconds', 'usage', 'metrics', 'links'):
            row.pop(field, None)
        attempt['result'] = result
        row.update(result)
        self.save()
        print(f'{entry["id"]}: {row["status"]}', flush=True)

    def execute(self, key_file, jobs, retry_failed=False):
        entries = self.plan['entries']
        self.state['status'] = 'running'
        self.save()
        active = {}
        try:
            # Reconcile receipts after a controller crash before choosing any new work.
            for entry in entries:
                row = self.state['benchmarks'][entry['id']]
                if row['status'] == 'running' and row['attempts']:
                    self.finish_attempt(entry, None)
                if self.first_scored:
                    continue  # Preflight only when a candidate is about to launch.
                if row['status'] in SUCCESS or (row['status'] == 'failed' and not retry_failed):
                    continue
                if row['status'] != 'prepared':
                    self.prepare(entry)
            if self.mode == 'run':
                ready = {'prepared'}
                if self.first_scored:
                    ready.update({'pending', 'preparing'})
                    if retry_failed:
                        ready.update({'failed', 'setup_failed', 'unscored'})
                pending = [entry for entry in entries if self.state['benchmarks'][entry['id']]['status'] in ready]
                rows = self.state['benchmarks']
                while pending or active:
                    while pending and len(active) < jobs:
                        running_outputs = {active_entry['native_output'] for active_entry, _, _ in active.values()}
                        if self.first_scored:
                            covered = self.coverage()
                            for candidate in pending[:]:
                                row = rows[candidate['id']]
                                if covered[row['benchmark_id']]:
                                    if row['status'] in {'pending', 'preparing', 'prepared'}:
                                        row['status'] = 'skipped'
                                    pending.remove(candidate)
                            active_groups = {rows[name]['benchmark_id'] for name in active}
                        else:
                            active_groups = set()
                        index = next((i for i, item in enumerate(pending)
                                      if item['native_output'] not in running_outputs
                                      and rows[item['id']]['benchmark_id'] not in active_groups), None)
                        if index is None:
                            break
                        entry = pending.pop(index)
                        name = entry['id']
                        row = rows[name]
                        if row['status'] != 'prepared':
                            self.prepare(entry)
                            if row['status'] != 'prepared':
                                continue
                        logfile = self.directory / f'{name}.run.{len(row["attempts"]) + 1}.log'
                        row['attempts'].append({'log': str(logfile.relative_to(self.root)), 'started_at': now()})
                        row['status'] = 'running'
                        self.save()
                        command = runner_command(entry, self.plan['model'], key_file=key_file)
                        try:
                            process = self.launch(command, logfile)
                        except OSError as exc:
                            self.finish_attempt(entry, 1, str(exc))
                        else:
                            timeout = self.plan.get('attempt_timeout_seconds') if self.first_scored else None
                            active[name] = (entry, process, time.monotonic() + timeout if timeout else None)
                            row['attempts'][-1]['pid'] = process.pid
                            self.save()
                            print(f'{name}: running', flush=True)
                    for name, (entry, process, deadline) in list(active.items()):
                        code = process.poll()
                        if code is not None:
                            self.finish_attempt(entry, code)
                            del active[name]
                        elif deadline is not None and time.monotonic() >= deadline:
                            stop_processes([process])
                            self.finish_attempt(entry, process.returncode, 'Native attempt timed out')
                            del active[name]
                        else:
                            attempt = self.state['benchmarks'][name]['attempts'][-1]
                            # Expose the native run directory as soon as the child announces it.
                            if not attempt.get('run_directory'):
                                try:
                                    native = announced_run(self.root / attempt['log'],
                                                           self.root / entry['native_output'])
                                except ValueError:
                                    # A malformed receipt will be reported with the terminal result.
                                    native = None
                                if native:
                                    attempt['run_directory'] = str(native.relative_to(self.root))
                                    self.state['benchmarks'][name]['links'] = {
                                        'Runner log': attempt['log'],
                                        'Native configuration': str((native / 'config.json').relative_to(self.root))}
                                    self.save()
                    if active:
                        time.sleep(1)
        except BaseException:
            stop_processes([process for _, process, _ in active.values()])
            for entry, process, _ in active.values():
                self.finish_attempt(entry, process.returncode)
            self.state['status'] = 'interrupted'
            self.save()
            raise
        expected = {'prepared'} if self.mode == 'prepare' else {'scored'}
        success = (all(self.coverage().values()) if self.first_scored else
                   all(row['status'] in expected for row in self.state['benchmarks'].values()))
        self.state['status'] = 'completed' if success else 'completed_with_gaps'
        self.save()
        return 0 if success else 1
