"""Reproducible manifests for standalone core benchmark runs."""
import hashlib
import importlib.metadata
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from prospective_control.personal_world.runner import new_run
from prospective_control.personal_world.audit import save_json
from prospective_control.human_workspace.snapshots import freeze_sources


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def begin(name, config, extra_paths=()):
    directory = new_run(ROOT / 'outputs' / 'RQ1' / name, 'core')
    config.update(status='running', qualification='public_developer_visible_benchmark',
        model_seed=None, model_seed_support='unsupported_not_sent', cost_usd=None,
        cost_status='provider_does_not_report_price', backend='OpenAI Responses', python=sys.version,
        response_text_policy='final_answer phase, otherwise legacy unphased; raw commentary retained')
    save_json(directory / 'config.json', config)
    paths = []
    for folder in ['src/prospective_control', 'adapters/pmbench', 'adapters/tau2', 'experiments/RQ1']:
        paths.extend(p for p in (ROOT / folder).rglob('*.py') if '__pycache__' not in p.parts)
    paths.extend((ROOT / 'data/tokenizers/o200k_base').glob('*'))
    paths.extend([ROOT / 'environments/rq1_core_requirements.lock.txt', ROOT / 'environments/tau2_v020.json'])
    paths.extend(extra_paths)
    freeze_sources(directory, ROOT, paths)
    save_json(directory / 'dependencies.json', sorted([
        {'name': d.metadata['Name'], 'version': d.version} for d in importlib.metadata.distributions()],
        key=lambda d: d['name'].lower()))
    print('RUN_DIR=' + str(directory), flush=True)
    return directory


def usage(directory):
    import json
    totals = {'calls': 0, 'attempts': 0, 'input_tokens': 0, 'output_tokens': 0,
              'cost_usd': None, 'cost_status': 'unknown_provider_price'}
    for path in directory.rglob('*.jsonl'):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row.get('kind') == 'model.request':
                totals['attempts'] += 1
            if row.get('kind') != 'model.response':
                continue
            totals['calls'] += 1
            for key in ['input_tokens', 'output_tokens']:
                totals[key] += row['data'].get('usage', {}).get(key, 0)
    save_json(directory / 'usage.json', totals)
    return totals
