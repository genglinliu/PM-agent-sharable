"""Campaign jobs retain native denominators, failures and resume receipts."""
import json
from pathlib import Path
import tempfile
import unittest

from prospective_control.evaluation.suite import Campaign, FIRST_SCORED, make_plan
from prospective_control.evaluation.suite_results import read_json
from prospective_control.runtime.ownership import WorkspaceOwner

LAUNCHER = """#!/bin/bash
set -eu
name=$1
shift
for arg in "$@"; do
    if [ "$arg" = '--prepare-only' ]; then
        if [ "$name" = halo ]; then test -f retry_setup; fi
        exit 0
    fi
done
if [ "$name" = proact ] && [ ! -f retry_run ]; then exit 3; fi
case "$name" in
  tau2) rq=1; scores='[{"status":"completed","reward":0}]' ;;
  halo) rq=2; scores='[{"status":"completed","judge":{"verdict":"acceptable"}}]' ;;
  proact) rq=2; scores='[{"anticipation_precision":0.5,"total_coverage":0.25}]' ;;
esac
run="$PWD/outputs/RQ$rq/${name}_core/core_fixture"
mkdir -p "$run"
printf 'RUN_DIR=%s\\n' "$run"
printf '%s' '{"status":"completed"}' > "$run/config.json"
printf '%s' "$scores" > "$run/scores.json"
"""


class EvaluationSuiteTest(unittest.TestCase):
    def test_first_scored_advances_then_skips_and_resumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            launcher = root / 'experiments/RQ1/run_benchmark.sh'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('''set -eu
outcome=$2
if [[ "$*" == *--prepare-only* ]]; then
    test "$outcome" != bad_setup
    exit
fi
case "$outcome" in
    blocked) echo 'Fixture provider refused this candidate'; exit 3 ;;
    slow) sleep 30 ;;
esac
run="$PWD/outputs/RQ1/tau2_core/$outcome"
mkdir -p "$run"
printf 'RUN_DIR=%s\\n' "$run"
echo '{"status":"completed"}' > "$run/config.json"
echo '{}' > "$run/artifacts.json"
if [ "$outcome" != unscored ]; then
    echo '[{"reward":0}]' > "$run/scores.json"
fi
''')
            directory = root / 'campaign'
            candidates = ['bad_setup', 'blocked', 'slow', 'unscored', 'scored', 'unneeded']
            plan = {'profile': 'fixture', 'model': 'fixture', 'manifest_sha256': 'fixture',
                    'completion_goal': FIRST_SCORED, 'attempt_timeout_seconds': 1,
                    'entries': [{'id': outcome, 'benchmark': 'tau2', 'rq': 1, 'name': 'tau2', 'scope': outcome,
                                 'args': [outcome], 'native_output': 'outputs/RQ1/tau2_core'}
                                for outcome in candidates]}
            for retry in (False, True):
                owner = WorkspaceOwner(directory)
                try:
                    campaign = Campaign(root, directory, plan, 'run', owner.handle.fileno(), 'fixture')
                    self.assertEqual(campaign.execute(root / 'fixture_key', 2, retry), 0)
                finally:
                    owner.close()
                summary = read_json(directory / 'summary.json')
                rows = summary['benchmarks']
                self.assertEqual(summary['coverage'], {'tau2': 'scored'})
                self.assertEqual([rows[x]['status'] for x in candidates],
                                 ['setup_failed', 'failed', 'failed', 'unscored', 'scored', 'skipped'])
                self.assertEqual([len(rows[x]['attempts']) for x in candidates], [0, 1, 1, 1, 1, 0])
                self.assertEqual(rows['slow']['error'], 'Native attempt timed out')
                self.assertIn('1/1 benchmarks', (directory / 'report.html').read_text())

            two = root / 'two-samples'
            owner = WorkspaceOwner(two)
            try:
                campaign = Campaign(root, two, {**plan, 'samples_per_benchmark': 2}, 'run',
                                    owner.handle.fileno(), 'fixture')
                self.assertEqual(campaign.execute(root / 'fixture_key', 2), 0)
            finally:
                owner.close()
            summary = read_json(two / 'summary.json')
            self.assertEqual(summary['scored_entries'], {'tau2': ['scored', 'unneeded']})

    def test_seeded_manifest_orders_distinct_candidates_and_validates_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / 'pool.json'
            manifest.write_text(json.dumps({'schema_version': 1, 'profile': 'fixture', 'model': 'fixture',
                'completion_goal': FIRST_SCORED, 'attempt_timeout_seconds': 1, 'entries': [
                    {'id': f'tau2-{i}', 'benchmark': 'tau2', 'rq': 1, 'args': [str(i)],
                     'native_output': 'outputs/RQ1/tau2_core'} for i in range(6)
                ]}))
            first = make_plan(root, manifest, None, samples_per_benchmark=2, sampling_seed=23)
            self.assertEqual(first, make_plan(root, manifest, None, samples_per_benchmark=2, sampling_seed=23))
            second = make_plan(root, manifest, None, samples_per_benchmark=2, sampling_seed=29)
            self.assertNotEqual(first['entries'], second['entries'])
            self.assertCountEqual([e['id'] for e in first['entries']], [f'tau2-{i}' for i in range(6)])
            with self.assertRaisesRegex(ValueError, 'candidate pool'):
                make_plan(root, manifest, None, samples_per_benchmark=7)

    def test_prepare_failure_and_resume_do_not_replay_a_scored_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            launcher = root / 'experiments/RQ1/run_benchmark.sh'
            launcher.parent.mkdir(parents=True)
            launcher.write_text(LAUNCHER)
            directory = root / 'campaign'
            plan = {'profile': 'fixture', 'model': 'fixture', 'manifest_sha256': 'fixture', 'entries': [
                {'id': name, 'rq': rq, 'name': name, 'scope': '1 native unit', 'args': [],
                 'native_output': f'outputs/RQ{rq}/{name}_core'}
                for name, rq in [('tau2', 1), ('halo', 2), ('proact', 2)]
            ]}

            def run(retry=False):
                owner = WorkspaceOwner(directory)
                try:
                    campaign = Campaign(root, directory, plan, 'run', owner.handle.fileno(), 'fixture')
                    code = campaign.execute(root / 'fixture_key', 2, retry)
                    return code, read_json(directory / 'summary.json')['benchmarks']
                finally:
                    owner.close()

            code, rows = run()
            self.assertEqual(code, 1)
            self.assertEqual(rows['tau2']['metrics'], [{'name': 'Reward', 'value': 0, 'n': 1}])
            self.assertEqual(rows['halo']['status'], 'setup_failed')
            self.assertEqual(rows['proact']['status'], 'failed')
            (root / 'retry_setup').touch()
            code, rows = run()
            self.assertEqual(code, 1)
            self.assertEqual(rows['halo']['status'], 'scored')
            self.assertEqual(len(rows['proact']['attempts']), 1)
            (root / 'retry_run').touch()
            code, rows = run(retry=True)
            self.assertEqual(code, 0)
            self.assertEqual(len(rows['tau2']['attempts']), 1)
            self.assertEqual(len(rows['halo']['attempts']), 1)
            self.assertEqual(len(rows['proact']['attempts']), 2)
            self.assertIn('Native scores', (directory / 'report.html').read_text())

            owner = WorkspaceOwner(directory)
            try:
                with self.assertRaisesRegex(ValueError, 'different manifest'):
                    Campaign(root, directory, {**plan, 'model': 'changed'}, 'run', owner.handle.fileno(), 'fixture')
            finally:
                owner.close()


if __name__ == '__main__':
    unittest.main()
