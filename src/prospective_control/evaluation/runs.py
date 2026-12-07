"""One experiment lifecycle across native benchmarks and model roles."""
import hashlib
import importlib.metadata
import json
import sys
import time
import traceback
from pathlib import Path

from prospective_control.agent import OpenAIClient
from prospective_control.artifacts import seal_run
from prospective_control.human_workspace.snapshots import freeze_sources
from prospective_control.personal_world.audit import Audit, save_json
from prospective_control.personal_world.runner import new_run


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Run:
    def __init__(self, root, rq, name, config, extra_paths=()):
        self.root, self.started = Path(root).resolve(), time.monotonic()
        self.directory = new_run(self.root / 'outputs' / f'RQ{rq}' / name, 'core')
        self.config = {**config, 'status': 'running', 'qualification': 'public_developer_visible_benchmark',
                       'backend': 'OpenAI Responses', 'model_seed': None,
                       'model_seed_support': 'unsupported_not_sent', 'cost_usd': None,
                       'cost_status': 'provider_price_unknown', 'python': sys.version}
        save_json(self.directory / 'config.json', self.config)
        paths = []
        for folder in ('src/prospective_control', 'adapters', 'experiments/RQ1', 'experiments/RQ2', 'experiments/RQ3'):
            paths += [p for p in (self.root / folder).rglob('*') if p.is_file()
                      and p.suffix in {'.py', '.sh'} and '__pycache__' not in p.parts]
        paths += list((self.root / 'data/tokenizers/o200k_base').glob('*'))
        paths += [p for p in (self.root / 'environments/benchmarks').rglob('*') if p.is_file()]
        paths += list(extra_paths)
        freeze_sources(self.directory, self.root, sorted(set(paths)))
        save_json(self.directory / 'dependencies.json', sorted([
            {'name': d.metadata['Name'], 'version': d.version} for d in importlib.metadata.distributions()],
            key=lambda d: d['name'].lower()))
        print('RUN_DIR=' + str(self.directory), flush=True)

    def finish(self, scores=None, error=None):
        if scores is not None:
            save_json(self.directory / 'scores.json', scores)
        if error is not None:
            self.config.update(status='interrupted' if isinstance(error, KeyboardInterrupt) else 'failed',
                               error_type=type(error).__name__, error=str(error))
            (self.directory / 'failure.log').write_text(''.join(traceback.format_exception(error)))
        else:
            self.config['status'] = 'completed'
        totals = {'attempts': 0, 'calls': 0, 'input_tokens': 0, 'output_tokens': 0,
                  'cost_usd': None, 'cost_status': 'provider_price_unknown'}
        seen = {}
        for path in self.directory.rglob('*.jsonl'):
            for line in path.read_text().splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                identity = row.get('event_id')
                if identity in seen:
                    if seen[identity] != row.get('hash'):
                        raise ValueError('Conflicting copied audit event identity')
                    continue
                if identity:
                    seen[identity] = row.get('hash')
                totals['attempts'] += row.get('kind') == 'model.request'
                if row.get('kind') == 'model.response':
                    totals['calls'] += 1
                    for key in ('input_tokens', 'output_tokens'):
                        totals[key] += row['data'].get('usage', {}).get(key, 0)
        self.config.update(duration_seconds=time.monotonic() - self.started, usage=totals)
        save_json(self.directory / 'config.json', self.config)
        save_json(self.directory / 'usage.json', totals)
        seal_run(self.root, self.directory, extra_keep=[str(p.relative_to(self.root))
                 for p in self.directory.glob('*.json')])
        return self.config


class RecordedClient:
    """Record exact non-agent requests and raw responses with actor provenance."""
    def __init__(self, directory, actor, model, key_file):
        self.audit = Audit(Path(directory) / f'{actor}.jsonl')
        self.actor, self.current = actor, None
        self.client = OpenAIClient(model, Path(key_file), response_hook=self._response)

    def _response(self, value):
        self.audit.append(self.actor, 'model.response', value, (self.current,))

    def json(self, name, schema, instructions, payload, limit=2200):
        self.current = self.audit.append(self.actor, 'model.request', {
            'model': self.client.model, 'schema_name': name, 'schema': schema,
            'instructions': instructions, 'input': payload, 'max_output_tokens': limit,
            'reasoning_effort': 'low', 'model_seed': None})
        try:
            return self.client._json(name, schema, instructions, payload, limit)
        except BaseException as error:
            self.audit.append(self.actor, 'model.failure', {'error': str(error)}, (self.current,))
            raise
