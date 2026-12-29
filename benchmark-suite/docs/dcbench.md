# DC-Bench: implemented native bridge

November 12, 2026. RQ3. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh dcbench --prepare-only
bash experiments/RQ1/run_benchmark.sh dcbench --scenarios basic_format_table --runs 1 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/dcbench/agent.py`.
- Runner: `experiments/RQ3/run_dcbench.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ3/dcbench_core/`.

Retain native scenario orchestration, public correction traces, tool fixtures, control/treatment pair and rubric judge. The core captures its own Markdown memory from native public history; the query branch hides raw capture dialogue.

## Input and execution boundary

Whitelist delivered message/trace fields. Outcome labels, scenario grading state and correction rubrics stay in native runner/judge inputs. Use a fresh control and independently restored treatment.

## Next work and validation

Use --scenarios all and repeated --runs. Count forked capture model events once using their audit IDs.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
