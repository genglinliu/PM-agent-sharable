# π-Bench: implemented native bridge

November 12, 2026. RQ2. Read [the core contract](core.md) and [the execution guide](evaluation.md).

## Run

```bash
bash experiments/RQ1/run_benchmark.sh pibench --prepare-only
bash experiments/RQ1/run_benchmark.sh pibench --user researcher --tasks researcher_task_012 --key-file /absolute/path/to/key.txt
```

## Implementation

- Adapter: `adapters/pibench/`.
- Runner: `experiments/RQ2/run_pibench.py`.
- Pinned sources/data and dependency locks: `environments/benchmarks/`.
- Output: `outputs/RQ2/pibench_core/`.

Native BenchmarkRunner/UserAgent drive hidden-intent conversations. Isolated Docker services provide native AppWorld MCP and filesystem/shell/web tools. Cumulative actual core I/O is translated to the official trace format; native checklist and proactiveness graders run.

## Input and execution boundary

Private profiles, task YAML and criteria stay host-side. The tool container sees the public workspace; AppWorld is a separate synthetic-world service. Preserve native JSON tool receipts and matching call identities.

## Next work and validation

Use a running Linux amd64-capable Docker daemon. Select a scored native independent task or its full dependency chain; some context-only tasks have N/A standalone scores. Native Brave web search needs a separate Brave key. Expand persistent task sequences and artifact coverage.

Verify preparation, one native paid episode, actual tool receipts/effects and native grading inputs. Retain failures and exact source snapshots before broad comparisons. Current development coverage is described in [evidence](evidence.md).
