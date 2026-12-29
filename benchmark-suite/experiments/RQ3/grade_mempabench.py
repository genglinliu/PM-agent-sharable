"""Grade retained native MemPABench probes with exact upstream prompts and validators."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
from prospective_control.evaluation.runs import Run, file_hash
from prospective_control.personal_world.audit import Audit, save_json


def grade(native_run, directory, model, key_file):
    directory.mkdir(parents=True, exist_ok=True)
    import openai
    from judge.pack import pack_run
    from judge.evaluator import JudgeReply, run_judge
    index_path = pack_run(native_run, project_root=ROOT / '.cache/benchmarks/nine/mempabench_runtime')
    index = json.loads(index_path.read_text())
    save_json(directory / 'native_pack_index.json', index)
    source = native_run / 'judge_input'
    inputs = directory / 'judge_input'
    shutil.copytree(source, inputs)
    for name in ('run_plan.yaml', 'resolved_gt.yaml'):
        shutil.copy2(native_run / name, directory / name)
    audit = Audit(directory / 'judge.jsonl')
    client = openai.OpenAI(api_key=key_file.read_text().strip(), max_retries=0, timeout=120)
    class Judge:
        def complete(self, *, system, user):
            request = {'model': model, 'messages': [{'role': 'system', 'content': system},
                {'role': 'user', 'content': user}], 'temperature': 0., 'max_tokens': 6000}
            event = audit.append('judge', 'model.request', {'request': request})
            try:
                response = client.chat.completions.create(**request)
                usage = response.usage
                audit.append('judge', 'model.response', {'raw_response': response.model_dump(mode='json'),
                    'usage': {'input_tokens': usage.prompt_tokens, 'output_tokens': usage.completion_tokens}}, (event,))
                return JudgeReply(response.choices[0].message.content, model,
                                  usage.prompt_tokens, usage.completion_tokens, None)
            except BaseException as exc:
                audit.append('judge', 'model.failure', {'error': str(exc)}, (event,))
                raise
    rows = []
    for probe in sorted(p for p in inputs.iterdir() if p.is_dir()):
        output = run_judge(probe, Judge(), model='openai/' + model, run_dir=directory)
        record = json.loads(output.read_text())
        rows.append({'probe_id': record['probe_id'], 'ix_face': record['ix_face'],
                     'text_face': record['text_face'], 'judge_id': record['judge_id']})
    result = {'scope': 'selected_native_probes', 'probe_count': len(rows), 'probes': rows}
    from harness.metrics import PROBE_IDS, compute_metrics
    if {r['probe_id'] for r in rows} == set(PROBE_IDS):
        result.update(scope='full_native_probe_suite', aggregate=compute_metrics(directory, 'llm__openai_' + model))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--model', default='gpt-4.1')
    p.add_argument('--key-file', type=Path, default=ROOT / 'credentials/.api_key_openai.txt')
    args = p.parse_args()
    args.run = args.run.resolve()
    runtime = ROOT / '.cache/benchmarks/nine/mempabench_runtime'
    sys.path.insert(0, str(runtime))
    manifest = json.loads((args.run / 'artifacts.json').read_text())
    archive = ROOT / manifest['archive']
    run = Run(ROOT, 3, 'mempabench_grading', {'parent_run': str(args.run.relative_to(ROOT)),
        'parent_archive_sha256': file_hash(archive), 'judge_model': args.model,
        'judge_condition': 'native_prompts_and_output_validator_with_OpenAI_judge',
        'upstream_reference_judge': 'google/gemini-3.8-flash'}, list(runtime.rglob('*.py')))
    error, scores = None, None
    try:
        with tempfile.TemporaryDirectory(dir=ROOT / '.cache') as temp:
            restored = Path(temp)
            with tarfile.open(archive) as bundle:
                bundle.extractall(restored, filter='data')
            plans = list(restored.rglob('run_plan.yaml'))
            native_run = next(p.parent for p in plans if (p.parent / 'steps').is_dir()
                              and (p.parent / 'resolved_gt.yaml').exists()
                              and 'checkpoints' not in p.parts and 'branches' not in p.parts)
            scores = grade(native_run, run.directory, args.model, args.key_file)
            print(json.dumps(scores, ensure_ascii=False), flush=True)
    except BaseException as exc:
        error = exc
        raise
    finally: run.finish(scores, error)


if __name__ == '__main__': main()
