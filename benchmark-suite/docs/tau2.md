# τ²-bench: Existing Integration and Evaluation Assignment — RQ1

## Run from this folder

Python 3.11 and uv are required. Preparation downloads and verifies pinned upstream code and dependencies; it makes zero model calls.

```bash
bash experiments/RQ1/run_core_benchmark.sh tau2 --prepare-only
bash experiments/RQ1/run_core_benchmark.sh tau2 --num-tasks 1 --trials 2 \
  --key-file /absolute/path/to/key.txt --model gpt-6-luna --user-model gpt-6-luna
```

The launcher creates `.venv-rq1`. Pin: v0.2.0, commit `f8de30c298689cbe0117d76a378e7315a17e5bd8`, verified against `environments/tau2_v020.json`. Upstream [README](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/README.md) and [run_task](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/run.py) define the native protocol.

## Current execution

`adapters/tau2/agent.py` translates native messages/tools into the shared core. Its LLMAgent ancestry satisfies the old runner's construction branch. Native orchestration executes tools; `ExecutionChannel` matches each receipt to the suspended core call. `adapters/tau2/user.py` retains native UserSimulator policy, role flipping, tools, and stopping, using our Responses JSON transport. Each task/trial gets a fresh core directory.

The launcher is `experiments/RQ1/run_tau2.py`. Defaults: retail/airline/telecom, first task per domain, one trial, 80 native steps, 10 errors, 200 core calls per episode, environment seed 42. `--trials` increments the environment seed across repetitions. Every internal model call is counted. Core time is a fixed reference epoch; public domain policies supply business dates. Fresh episodes are supported; mid-episode replay requires restoration work.

## Next assignment

Freeze a full task selection and repetitions, user model/transport, budgets, agent model, source/data hashes, and evaluator version. The current CLI selects task prefixes; a named official split/selection manifest requires a small launcher extension. Verify the task IDs and counts from `get_tasks` before starting a batch.

Report native ALL reward/breakdowns, per-domain success, failures including infrastructure failures, and pass^k using the official definition and sufficient independent repetitions. Save every native simulation plus core/user audit, exact model traffic, usage, and source archive. Keep v0.2.0 results identified by version. A current-leaderboard comparison requires a separately pinned matching protocol and user configuration.

Current evidence: 5/6 trials over three developer-visible tasks; details in [evidence](evidence.md). The initial assignment is to expand evaluation with the existing bridge. [Core API](core.md) and [evaluation workflow](evaluation.md) define shared acceptance and artifacts.
