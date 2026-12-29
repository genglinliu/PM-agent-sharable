"""Audit retained native runs, deduplicate copied model traffic and flag integration errors."""
import argparse
import json
from pathlib import Path
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.personal_world.audit import save_json
from prospective_control.evaluation.runs import file_hash

NAMES = {'gaia2_core', 'halo_core', 'proact_core', 'pibench_core', 'mempabench_core',
         'mempabench_grading', 'dcbench_core', 'vitabench_core', 'pmbench_core', 'tau2_core'}


def inspect(directory):
    config = json.loads((directory / 'config.json').read_text())
    seen, usage, errors = {}, {'attempts': 0, 'calls': 0, 'input_tokens': 0, 'output_tokens': 0}, []
    def consume(lines):
        for line in lines:
            if not line.strip(): continue
            row = json.loads(line)
            identity = row.get('event_id')
            if identity and identity in seen:
                if seen[identity] != row.get('hash'): raise ValueError('Conflicting copied audit event')
                continue
            if identity: seen[identity] = row.get('hash')
            usage['attempts'] += row.get('kind') == 'model.request'
            if row.get('kind') == 'model.response':
                usage['calls'] += 1
                for key in ('input_tokens', 'output_tokens'):
                    usage[key] += row['data'].get('usage', {}).get(key, 0)
            if row.get('kind') == 'tool.result':
                error = row.get('data', {}).get('error', '')
                if 'JSON serializable' in error or 'Unsupported native app result' in error:
                    errors.append({'event_id': identity, 'error': error})
    artifacts = directory / 'artifacts.json'
    if artifacts.exists():
        pointer = json.loads(artifacts.read_text())
        with tarfile.open(ROOT / pointer['archive']) as archive:
            for member in archive.getmembers():
                if member.isfile() and member.name.endswith('.jsonl'):
                    consume(archive.extractfile(member).read().decode().splitlines())
    else:
        for path in directory.rglob('*.jsonl'): consume(path.read_text().splitlines())
    effective = config['status']
    reasons = []
    if errors:
        effective = 'completed_with_adapter_errors' if effective == 'completed' else effective
        reasons.append('Native result serialization errors affected the rollout; use the later corrected run')
    scores_path = directory / 'scores.json'
    scores = json.loads(scores_path.read_text()) if scores_path.exists() else None
    if isinstance(scores, dict) and 'ledgers' in scores:
        failed = [key for ledger in scores['ledgers'] for key, value in ledger['steps'].items()
                  if value.get('status') != 'done']
        if failed:
            effective = 'failed'
            reasons.append('Native ledger contains failed/incomplete steps: ' + ', '.join(sorted(set(failed))))
    if isinstance(scores, dict) and 'evaluation' in scores and scores['evaluation'].get('checklist_evaluated_tasks') == 0:
        effective = 'interaction_only'
        reasons.append('Native selection has no scored checklist tasks; its context-task results are N/A')
    review = {'run': str(directory.relative_to(ROOT)), 'recorded_status': config['status'],
        'effective_status': effective, 'review_reasons': reasons, 'unique_model_usage': usage,
        'original_config_sha256': file_hash(directory / 'config.json'), 'transport_errors': errors,
        'qualification': 'public_developer_visible_development_validation',
        'review_method': 'Original config/traces preserved; copied capture/checkpoint events counted once'}
    save_json(directory / 'run_review.json', review)
    return review


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', default='2026_11_12')
    parser.add_argument('--output', type=Path, default=ROOT / 'docs/analysis/2026_11_12/nine_benchmark_runs.json')
    args = parser.parse_args()
    rows = []
    for rq in ('RQ1', 'RQ2', 'RQ3'):
        if not (ROOT / 'outputs' / rq).is_dir(): continue
        for folder in sorted((ROOT / 'outputs' / rq).iterdir()):
            if folder.name not in NAMES: continue
            for directory in sorted(folder.glob('*' + args.date + '*')):
                if (directory / 'config.json').exists(): rows.append(inspect(directory))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save_json(args.output, rows)
    print(json.dumps({'runs_reviewed': len(rows), 'output': str(args.output)}, indent=2))
