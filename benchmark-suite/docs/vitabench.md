# VitaBench 2.0: implemented native bridge

November 12, 2026. RQ3. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh vitabench --prepare-only
bash experiments/RQ1/run_benchmark.sh vitabench --num-users 1 --max-subtasks 2 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/vitabench/agent.py`.
- Runner: `experiments/RQ3/run_vitabench.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ3/vitabench_core/`.

Native PersonalizationOrchestrator owns service tools, user simulation and trajectory scoring. One shared core persists per user; native public interaction history is captured and raw conversation resets at subtask boundaries.

## Input and execution boundary

Only native public profile/policy, delivered messages and provided interaction history reach the core. Subtask graders, private preferences and future subtask plans stay host-side.

## Next work and validation

Omit --max-subtasks for a full user sequence and expand --num-users/--offset. Preserve role-specific user/judge traffic and native outcome windows.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
