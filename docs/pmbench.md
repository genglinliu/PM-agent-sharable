# PM-Bench: Existing Integration — RQ1

## Run from this folder

Python 3.11 and uv are required. The runtime, scenario, and scorer are bundled.

```bash
bash experiments/RQ1/run_core_benchmark.sh pmbench --prepare-only
# Small paid development prefix:
bash experiments/RQ1/run_core_benchmark.sh pmbench --max-steps 2 \
  --key-file /absolute/path/to/key.txt
# Full development week:
bash experiments/RQ1/run_core_benchmark.sh pmbench --key-file /absolute/path/to/key.txt
```

The launcher creates `.venv-rq1`; default model is `gpt-6-luna`, with 1,200 core calls for the full week. Provenance is in `environments/pmbench_v9.json`. The bundled vendor runtime is unmodified. The [upstream repository](https://github.com/genglinliu/PMBench/tree/e1093c470c8981daf522d4ef047a7c3a71e077d7) and bundled upstream README describe its original distribution.

## Interface and scoring

`adapters/pmbench/environment.py` delivers visible day instructions, current scenes/options/action menus, and scored public queries. The core chooses `Activity.submit` with A/B/C and exact current action handles. Task inference, memory, scheduling, monitoring, revision, and cancellation belong to the core.

At day start the scene tools are unavailable. Each scene advances public time through one charged clock query, mapped to Monday January 1, 2024 UTC; additional queries are counted. Raw cue IDs, metadata, future schedules, and scorer labels remain in the environment.

`experiments/RQ1/run_pmbench_core.py` invokes the native scorer. A truncated development run creates an explicit scoring prefix and records its hash/scope. Report full-week Set-F1, precision, recall, query counts, and native breakdowns for time/event, cross-day, revisions, and cancellations.

The fixed 80-scene week is developer-visible. Current core evidence is 61.7% Set-F1; see [evidence](evidence.md). Future comparisons should freeze the core, prompts, budgets, and exact scenario before repetitions. Changing the scenario creates a new evaluation condition with its own hash. Preserve failures and raw traces using the [common workflow](evaluation.md).
