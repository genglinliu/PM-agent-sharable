# ProActEval: implemented native bridge

November 12, 2026. RQ2. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh proact --prepare-only
bash experiments/RQ1/run_benchmark.sh proact --num-scenarios 1 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/proact/environment.py`.
- Runner: `experiments/RQ2/run_proact.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ2/proact_core/`.

Retain native ExternalFactStore, user simulator, coverage judge and metric formulas. The shared-core condition receives one idle opportunity per turn with a bounded search budget. Native prompts use recorded Responses transport.

## Input and execution boundary

Only the public profile, obtained search results and delivered dialogue reach the core. Private needs, fact-sheet construction and coverage labels stay runner-side.

## Next work and validation

Compare conversation/idle budgets and repeated seeds with the same recorded condition. The native ONNX embedding dependency has a pinned URL and digest.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
