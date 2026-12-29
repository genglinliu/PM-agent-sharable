# HALO: implemented native bridge

November 12, 2026. RQ2. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh halo --prepare-only
bash experiments/RQ1/run_benchmark.sh halo --num-scenarios 1 --checkpoints 0 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/halo/environment.py`.
- Runner: `experiments/RQ2/run_halo.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ2/halo_core/`.

Run native public checkpoint views, inspection commands and one final intervention/silence decision per checkpoint. Native state effects and automatic verdicts are retained.

## Input and execution boundary

Future event suffixes and intervention labels stay outside the core. Use isolated state copies for native inspections and final-effect grading.

## Next work and validation

Expand scenarios and domains after reviewing complete checkpoint traces. Automatic judging awaits upstream human calibration.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
