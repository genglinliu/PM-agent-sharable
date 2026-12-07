# MemPABench: implemented native bridge

November 12, 2026. RQ3. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh mempabench --prepare-only
bash experiments/RQ1/run_benchmark.sh mempabench --acc-range 14-15 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/mempabench/agent.py`.
- Runner: `experiments/RQ3/run_mempabench.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ3/mempabench_core/`.

The prospective_control_file condition uses CoreAgent memory/policy inside native IX execution services. Preserve selection, rendering, holds, consent, releases, state-server effects, forced events, checkpoint cloning and read-only probes. Native judge packing/rubrics/evidence checks use a separately identified OpenAI judge.

## Input and execution boundary

Private preference matrices, resolved ground truth, script/beat plans and evaluator labels remain runner-side. Current-turn protocol and delivered dialogue reach the core. Probe raw-history cutoffs and parent-memory isolation are enforced.

## Next work and validation

Expand the native accumulation timeline using --acc-range or --acc-list. Native cut points select probes. Full E1–E4 aggregation requires all 33 probes. --skip-grading retains rollout evidence for separate grading; grade_mempabench.py grades an archived run.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
