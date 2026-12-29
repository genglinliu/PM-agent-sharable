# Validation checklist

Run commands from this repository root.

```bash
make setup-core
make test
bash experiments/RQ1/run_benchmark.sh halo --prepare-only
bash experiments/RQ1/run_benchmark.sh halo --num-scenarios 1 --checkpoints 0 --key-file /absolute/path/to/key.txt
```

Core checks cover public observations, actual tool receipts, independent operation without ARE, scheduling validation, progressive memory, history cutoffs, source-read isolation, checkpoint rebinding and read-only branches. Adapter checks cover nested native value serialization, copied-event usage accounting and exact Pi-Bench tool JSON/call identities.

For every native benchmark, inspect one completed conversation, actual effects and native scoring inputs before scaling. Check unsupported model seeds, role-specific traffic, failures, configured budgets and source/data hashes. Native score failures should remain visible. Correct protocol failures and retain the failed run before starting a new implementation version.

The benchmark-specific dependency environments provide optional native tests. `make test` uses the minimal standalone core environment; ARE-specific checks run in the Gaia2/Web environment.
