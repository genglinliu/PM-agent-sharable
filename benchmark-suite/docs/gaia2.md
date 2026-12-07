# Gaia2: implemented native bridge

November 12, 2026. RQ1. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh gaia2 --prepare-only
bash experiments/RQ1/run_benchmark.sh gaia2 --categories execution time --num-tasks 1 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/gaia2/agent.py`.
- Runner: `experiments/RQ1/run_gaia2.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ1/gaia2_core/`.

Use native ScenarioRunner with preprocessing, graph-judge turn triggers, public notifications and a fixed simulated latency per model call. Public timers wake through native System wait. Native nested dataclass results cross a recursive JSON boundary. Official filesystem data is prepared and snapshotted.

## Input and execution boundary

Only public tool schemas, policy and delivered notifications enter the core. Oracle execution and graph-judge state remain in the runner.

## Next work and validation

Increase category/task coverage and examine tool errors, waiting and revision behavior; preserve native time semantics.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
