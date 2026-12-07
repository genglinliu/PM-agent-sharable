"""Verify preserved run evidence and reconstruct API counts without model calls."""
import argparse
import hashlib
import json
import tarfile
from pathlib import Path
from _common import ROOT
from prospective_control.artifacts import verify
from prospective_control.personal_world.audit import save_json


def review(directory):
    config = json.loads((directory / 'config.json').read_text())
    artifact = json.loads((directory / 'artifacts.json').read_text())
    verify(ROOT, ROOT / artifact['manifest'])
    source = json.loads((directory / 'source_snapshot.json').read_text())
    with tarfile.open(ROOT / source['archive']) as bundle:
        hashes = {m.name: hashlib.sha256(bundle.extractfile(m).read()).hexdigest()
                  for m in bundle.getmembers() if m.isfile()}
    if hashes != source['files']:
        raise ValueError('Source snapshot integrity mismatch')
    counts = {'attempts': 0, 'responses': 0, 'input_tokens': 0, 'output_tokens': 0}
    operations, failures, task_events = {}, {}, {}
    with tarfile.open(ROOT / artifact['archive']) as bundle:
        for member in bundle.getmembers():
            if not (member.name.endswith('/audit.jsonl') or '/user_' in member.name and member.name.endswith('.jsonl')):
                continue
            for line in bundle.extractfile(member):
                row = json.loads(line)
                kind = row.get('kind')
                if kind == 'model.request': counts['attempts'] += 1
                if kind == 'model.response':
                    counts['responses'] += 1
                    for key in ['input_tokens', 'output_tokens']:
                        counts[key] += row['data'].get('usage', {}).get(key, 0)
                if kind == 'model.decision':
                    operation = row['data'].get('wire_operation_kind', 'legacy')
                    operations[operation] = operations.get(operation, 0) + 1
                if kind in {'model.failure', 'decision.rejected', 'session.error'}:
                    error = row['data'].get('error', '')
                    failures[error] = failures.get(error, 0) + 1
                if kind and kind.startswith(('task.', 'monitor.')):
                    task_events[kind] = task_events.get(kind, 0) + 1
    expected = config.get('usage', {})
    for key in ['input_tokens', 'output_tokens']:
        if counts[key] != expected.get(key): raise ValueError('Usage mismatch: ' + key)
    if counts['responses'] != expected.get('calls'):
        raise ValueError('Response count mismatch')
    return {'run': str(directory.relative_to(ROOT)), 'status': config['status'],
            'benchmark': config['benchmark'], 'api': counts, 'operations': operations,
            'failure_event_counts': failures, 'task_event_counts': task_events,
            'archive_verified': True, 'source_verified': True,
            'source_content_hash': source['content_hash']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = [review(directory) for name in ['tau2_core', 'pmbench_core']
            for directory in sorted((ROOT / 'outputs/RQ1' / name).glob('core_*'))
            if (directory / 'artifacts.json').exists()]
    save_json(args.output, {'runs': rows, 'total_api': {
        key: sum(row['api'][key] for row in rows)
        for key in ['attempts', 'responses', 'input_tokens', 'output_tokens']},
        'cost_usd': None, 'cost_status': 'provider_price_unknown'})
    print(json.dumps({'verified_runs': len(rows), 'output': str(args.output)}, ensure_ascii=False))


if __name__ == '__main__': main()
