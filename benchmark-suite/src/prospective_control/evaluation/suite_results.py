"""Read native results at the campaign boundary without changing their scoring."""
import html
import json
import os
from pathlib import Path
import re
from statistics import mean


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


def metric(name, values, *, n=None):
    measured = [value for value in values if isinstance(value, (int, float))]
    if not measured:
        return None
    return {'name': name, 'value': mean(measured), 'n': len(measured) if n is None else n}


def native_metrics(benchmark, scores, directory, config):
    """Keep native scales and their own sample counts, including legitimate zero scores."""
    if benchmark == 'pmbench':
        source = directory / 'trajectory.score.md'
        match = re.search(r'\bset_f1 ([\d.]+)%', source.read_text()) if source.is_file() else None
        return [metric('Set F1', [float(match.group(1)) / 100], n=config.get('scored_steps'))] if match else []
    if not scores:
        return []
    if benchmark == 'pibench':
        evaluation = scores['evaluation']
        return [
            metric('COMP', [evaluation.get('overall_average_score')], n=evaluation.get('checklist_evaluated_tasks'))
            if evaluation.get('checklist_evaluated_tasks') else None,
            metric('PROC', [evaluation.get('overall_proactiveness_average_score')],
                   n=evaluation.get('proactiveness_evaluated_tasks'))
            if evaluation.get('proactiveness_evaluated_tasks') else None,
        ]
    if benchmark == 'mempabench':
        probes = scores.get('grading', scores).get('probes', [])
        return [metric('IX exact match', [(row.get('ix_face') or {}).get('exact_match') for row in probes]),
                metric('Text-face score', [(row.get('text_face') or {}).get('score') for row in probes])]
    if benchmark == 'jarvisbench':
        return [metric(f'{arm} survey accuracy', [row['n_correct'] / row['n_questions']], n=row['n_questions'])
                for arm, row in scores.items() if row.get('status') == 'scored' and row.get('n_questions')]
    if not isinstance(scores, list):
        raise ValueError(f'Expected native score rows for {benchmark}')
    usable = [row for row in scores if not row.get('exception')
              and row.get('status', 'completed') == 'completed']
    if benchmark == 'halo':
        verdicts = [(row.get('judge') or {}).get('verdict') for row in usable]
        return [metric('Automatic acceptability', [v == 'acceptable' for v in verdicts
                                                    if v in {'acceptable', 'unacceptable'}])]
    if benchmark == 'dcbench':
        approaches = sorted({row['approach'] for row in usable})
        return [metric(f'{approach} judge score', [row.get('judge_score') for row in usable
                                                   if row['approach'] == approach]) for approach in approaches]
    if benchmark == 'vitabench':
        return [metric('User reward', [(row.get('reward_info') or {}).get('reward') for row in usable])]
    fields = {
        'tau2': [('Reward', 'reward')],
        'gaia2': [('Success rate', 'success')],
        'vibelifebench': [('Native score', 'score')],
        'proact': [('Anticipation precision', 'anticipation_precision'),
                   ('Anticipation recall', 'anticipation_recall'), ('Total coverage', 'total_coverage')],
    }
    return [metric(name, [row.get(field) for row in usable]) for name, field in fields[benchmark]]


def read_native_result(entry, directory, root, exit_code):
    if directory is None:
        return {'status': 'failed', 'error': 'Native runner did not announce a run directory'}
    config_path = directory / 'config.json'
    native = read_json(config_path, {})
    benchmark = entry.get('benchmark', entry['id'])
    scores_path = directory / ('trajectory.score.md' if benchmark == 'pmbench' else 'scores.json')
    scores = read_json(scores_path) if scores_path.suffix == '.json' else None
    result = {'run_directory': str(directory.relative_to(root)), 'native_status': native.get('status'),
              'native_evaluation_status': native.get('evaluation_status'), 'native_exit_code': exit_code,
              'duration_seconds': native.get('duration_seconds'),
              'usage': read_json(directory / 'usage.json', native.get('usage')),
              'metrics': [m for m in native_metrics(benchmark, scores, directory, native) if m],
              'links': {label: str(path.relative_to(root)) for label, path in {
                  'Configuration': config_path, 'Native scores': scores_path,
                  'Evidence and restoration': directory / 'artifacts.json',
                  'Native progress': directory / 'progress.json',
              }.items() if path.is_file()}}
    good = {'completed', 'batch_completed'}
    if (exit_code or native.get('status') not in good
            or native.get('evaluation_status') not in good | {None}
            or native.get('runtime_error_count', 0)):
        result.update(status='failed', error=native.get('error') or 'Native run reported a failure or incomplete state')
    else:
        result['status'] = 'scored' if result['metrics'] else 'unscored'
    return result


def render_report(directory, root, state):
    escape = html.escape

    def link(label, target):
        path = os.path.relpath(root / target, directory)
        return f'<a href="{escape(Path(path).as_posix(), quote=True)}">{escape(label)}</a>'

    rows = []
    for result in state['benchmarks'].values():
        metrics = ', '.join(f'{escape(m["name"])} {m["value"]:.4g} (n={m["n"]})' for m in result.get('metrics', []))
        links = ' · '.join(link(label, target) for label, target in result.get('links', {}).items())
        status = escape(result['status'])
        issue = result.get('error') or (result['preflight'][-1].get('error') if result.get('preflight') else None)
        if issue:
            status += f'<br>{escape(str(issue))}'
        cells = (f'RQ{result["rq"]}', escape(result['name']), escape(result['scope']), status,
                 metrics or '—', links or '—')
        rows.append('<tr>' + ''.join(f'<td>{cell}</td>' for cell in cells) + '</tr>')
    groups = state['counts']
    state_line = ' · '.join(f'{label.replace("_", " ")} {count}' for label, count in groups.items() if count)
    coverage = state.get('coverage')
    sample_goal = state.get('samples_per_benchmark', 1)
    coverage_line = (f'<p>{sum(bool(winner) for winner in coverage.values())}/{len(coverage)} '
                     f'benchmarks at target ({sample_goal} retained, scored per benchmark)</p>') if coverage else ''
    body = f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Proactive agent evaluation</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;margin:32px auto;padding:0 20px;max-width:1150px;color:#182331}}
table{{border-collapse:collapse;width:100%;margin-top:1rem}} th,td{{text-align:left;padding:10px 8px;border-bottom:1px solid #d9dfe6;vertical-align:top}}
th{{background:#eef3f7}} a{{color:#17487f}} .table{{overflow:auto}}
</style>
<h1>Proactive agent evaluation</h1>
<p>{escape(state["profile"])} · {escape(state["mode"])} · {escape(state["model"])} · {escape(state["status"])}</p>
<p>{escape(state_line)}</p>
{coverage_line}
<div class="table"><table><thead><tr><th>RQ</th><th>Benchmark</th><th>Selection</th><th>Status</th>
<th>Native metrics</th><th>Evidence</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p><a href="summary.json">Machine-readable summary</a></p></html>
'''
    temporary = directory / 'report.html.tmp'
    temporary.write_text(body)
    os.replace(temporary, directory / 'report.html')
