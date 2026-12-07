"""Run a small matched JARVIS-Bench survey comparison on the released text."""
import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from adapters.jarvisbench.survey import (
    first_per_domain, format_day, format_questions, joined_history, load_days,
    response_schema, run_core, score_survey,
)
from prospective_control.agent import OpenAIClient
from prospective_control.artifacts import seal_run
from prospective_control.human_workspace.snapshots import archive_files, freeze_sources
from prospective_control.personal_world.audit import Audit, digest, save_json
from prospective_control.personal_world.runner import new_run

BENCHMARKS = ROOT / 'environments' / 'benchmarks'
SOURCE_MANIFEST = BENCHMARKS / 'jarvisbench_source.json'
DATA_MANIFEST = BENCHMARKS / 'jarvisbench_data.json'
BASELINE_INSTRUCTIONS = (
    'Use the public daily activity records to predict which option this person would choose. '
    'Answer every question. Return one JSON object keyed by question number.'
)


def run_baseline(directory, days, survey, questions, model, key_file):
    audit = Audit(directory / 'audit.jsonl')
    payload = {'daily_activity': joined_history(days), 'survey': survey}
    schema = response_schema(questions)
    request = audit.append('baseline', 'model.request', {
        'model': model, 'instructions': BASELINE_INSTRUCTIONS, 'input': payload,
        'schema': schema, 'reasoning_effort': 'low', 'max_output_tokens': 2000,
    })
    client = OpenAIClient(model, key_file, response_hook=lambda response:
        audit.append('baseline', 'model.response', response, (request,)))
    result = client._json('jarvisbench_survey', schema, BASELINE_INSTRUCTIONS, payload, 2000)
    return json.dumps(result)


def usage(directory):
    totals = {'responses': 0, 'input_tokens': 0, 'output_tokens': 0, 'cached_input_tokens': 0}
    audit_path = directory / 'audit.jsonl'
    if audit_path.is_file():
        for line in audit_path.read_text().splitlines():
            row = json.loads(line)
            if row['kind'] == 'model.response':
                report = row['data'].get('usage') or {}
                totals['responses'] += 1
                totals['input_tokens'] += report.get('input_tokens') or 0
                totals['output_tokens'] += report.get('output_tokens') or 0
                totals['cached_input_tokens'] += (report.get('input_tokens_details') or {}).get('cached_tokens') or 0
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', default='z8a2', help='Released user ID')
    parser.add_argument('--history-days', type=int, default=3)
    parser.add_argument('--questions', nargs='+', help='Official question numbers. Default: first of each domain.')
    parser.add_argument('--model', default='gpt-5-nano')
    parser.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    parser.add_argument('--max-core-calls', type=int, default=10)
    parser.add_argument('--arm', choices=('both', 'whole_history', 'core_replay'), default='both')
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    if min(args.history_days, args.max_core_calls) <= 0:
        parser.error('History days and call limit must be positive')
    source = json.loads(SOURCE_MANIFEST.read_text())
    data = json.loads(DATA_MANIFEST.read_text())
    upstream = ROOT / source['source_directory']
    sys.path.insert(0, str(upstream))
    from eval.src import loader
    from eval.src.parser import parse_letters

    all_questions = loader.load_questions()
    numbers = args.questions or first_per_domain(all_questions)
    if set(numbers) - all_questions.keys() or len(set(numbers)) != len(numbers):
        parser.error('Question numbers must be unique and present in the official survey')
    questions = {number: all_questions[number] for number in numbers}
    data_path = (ROOT / data['files'][0]['path']).parent
    history = load_days(data_path, args.user, args.history_days)
    if args.arm != 'whole_history' and args.max_core_calls <= len(history):
        parser.error('CoreAgent call limit must leave a call for the survey after replay')
    days = [(index, format_day(index, events)) for index, events in history]
    survey = 'Choose the option this person would choose. Return a JSON map of question number to A, B, C or D.\n\n'
    survey += format_questions(questions)
    public = {'days': days, 'survey': survey}
    config = {'status': 'prepared', 'benchmark': 'JARVIS-Bench', 'condition': 'public_summary_prefix',
              'rq': 'RQ3', 'user': args.user, 'days': [index for index, _ in days],
              'n_events': sum(len(events) for _, events in history), 'questions': numbers, 'model': args.model,
              'backend': 'OpenAI Responses', 'reasoning_effort': 'low', 'arm': args.arm,
              'replay_decisions_per_day': 1,
              'max_core_calls': args.max_core_calls, 'model_seed': None, 'model_seed_support': 'unsupported_not_sent',
              'input_sha256': digest(public), 'quality': 'single-user development pilot',
              'source_commit': source['commit'], 'data_revision': data['revision'], 'pyarrow': version('pyarrow')}
    if args.prepare_only:
        print(json.dumps(config, ensure_ascii=False, indent=2))
        return 0
    if not args.key_file.is_file():
        parser.error('Provide a local API key with --key-file')

    directory = new_run(ROOT / 'outputs/RQ3/jarvisbench', 'matched_pilot')
    print(f'RUN_DIR={directory}', flush=True)
    config['status'] = 'running'
    save_json(directory / 'config.json', config)
    save_json(directory / 'public_inputs.json', public)
    scores = {}
    runners = {
        'whole_history': lambda: run_baseline(directory / 'whole_history', days, survey, numbers, args.model, args.key_file),
        'core_replay': lambda: run_core(directory / 'core_replay', days, survey, args.model, args.key_file, args.max_core_calls),
    }
    if args.arm != 'both':
        runners = {args.arm: runners[args.arm]}
    try:
        paths = [Path(__file__), Path(__file__).parents[1] / 'RQ1/run_benchmark.sh',
                 Path(__file__).parents[1] / 'RQ1/prepare_nine_benchmarks.py', SOURCE_MANIFEST, DATA_MANIFEST,
                 BENCHMARKS / 'native_requirements.lock.txt', *sorted((ROOT / 'adapters/jarvisbench').glob('*.py')),
                 *sorted((ROOT / 'src/prospective_control').rglob('*.py'))]
        freeze_sources(directory, ROOT, paths)
        save_json(directory / 'native_source_snapshot.json', archive_files(ROOT, {
            'JARVIS-Bench/' + name: (upstream / name).read_bytes() for name in source['files_sha256']
        }))
        # Assessment inputs stay runner-side. Resolve answer availability only after preparing public prompts.
        answers = json.loads((upstream / 'ground_truth/survey_ground_truth.json').read_text())[args.user]['answers']
        if any(number not in answers for number in numbers):
            raise ValueError('Missing native survey answer for selected question')
        for name, predict in runners.items():
            try:
                raw = predict()
                save_json(directory / name / 'answer.json', {'content': raw})
                scores[name] = {'status': 'scored', **score_survey(raw, questions, answers, parse_letters)}
            except Exception as exc:
                scores[name] = {'status': 'failed', 'error': str(exc)}
            print(name, {k: v for k, v in scores[name].items() if k != 'items'}, flush=True)
            save_json(directory / 'scores.json', scores)
        config['status'] = ('completed' if all(r['status'] == 'scored' for r in scores.values())
                            else 'completed_with_failures')
    except BaseException as exc:
        config.update(status='interrupted_or_failed', error=str(exc))
        raise
    finally:
        save_json(directory / 'usage.json', {name: usage(directory / name) for name in runners})
        save_json(directory / 'config.json', config)
        keep = {str(path.relative_to(ROOT)) for path in
                (directory / 'scores.json', directory / 'native_source_snapshot.json') if path.is_file()}
        seal_run(ROOT, directory, extra_keep=keep)
    return 0 if config['status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
