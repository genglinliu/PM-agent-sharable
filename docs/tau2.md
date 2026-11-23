# τ²-bench: Existing Integration and Evaluation Assignment — RQ1

## Run from this folder

Python 3.11 and uv are required. Preparation downloads and verifies pinned upstream code and dependencies; it makes zero model calls.

```bash
bash experiments/RQ1/run_core_benchmark.sh tau2 --prepare-only
bash experiments/RQ1/run_core_benchmark.sh tau2 --num-tasks 1 --trials 2 \
  --key-file /absolute/path/to/key.txt --model gpt-6-luna --user-model gpt-6-luna
```

The launcher creates `.venv-rq1`. Pin: v0.2.0, commit `f8de30c298689cbe0117d76a378e7315a17e5bd8`, verified against `environments/tau2_v020.json`. Upstream [README](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/README.md) and [run_task](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/run.py) define the native protocol.

## OpenRouter and baseline-matched protocol

Changes made on 2026-11-12, before any scored batch; validated with zero model calls (`--prepare-only`, core and native bridge tests). A paid run has not yet confirmed the OpenRouter response format.

- `src/prospective_control/agent.py` selects the Responses endpoint from the key: keys starting with `sk-or-` use `https://openrouter.ai/api/v1/responses` with `provider.require_parameters`; other keys use OpenAI. `MODEL_API_URL` overrides both. Each recorded response carries its `endpoint`.
- `--user-transport native` runs the unmodified native user simulator through LiteLLM chat completions with native tool calling; `adapters/tau2/user.py::NativeUser` only records each request, response and token count. The key file is exported to LiteLLM in-process (`sk-or-` keys use the `openrouter/` model prefix). The default remains `responses_json`.
- For `responses_json`, `--user-reasoning-effort none` omits the `reasoning` parameter and `--user-temperature` sets the temperature. All user settings are recorded in `config.json`.
- `experiments/RQ1/prepare_core_benchmarks.py` skips the one symbolic link in the pinned archive (`web/leaderboard/public/task-data/domains`); all 126 pinned files still verify.

Comparison target: PolicyGuard (arXiv 2606.29225v2), which reports the unmodified τ² ReAct agent with GPT 5.4, the default GPT 4.1 user simulator at temperature 0, 4 trials, 200 steps, 10 errors, and the full base splits (airline 50, retail 114, telecom 114). The matching command is:

```bash
bash experiments/RQ1/run_core_benchmark.sh tau2 --num-tasks 114 --trials 4 --max-steps 200 \
  --model openai/gpt-5.4 --user-model openai/gpt-4.1 \
  --user-transport native --key-file /absolute/path/to/openrouter_key.txt
```

Development evidence for the native transport (developer-visible tasks, 2026-11-15, run `core_2026_11_15_16_52_08`): with `responses_json`, GPT 4.1 at temperature 0 on the first five tasks per domain scored retail 4/5, airline 4/5, telecom 3/5. Both telecom failures ended at `max_steps` because the simulated user repeated one output (80 identical closing messages after a successful speed test; 74 identical `run_speed_test` calls whose accompanying text never reached the agent). Ten of the fifteen conversations contained repeated user messages. Those two episodes used about 3.9M of the run's 7.5M input tokens.

Known differences from that paper: the agent uses low reasoning effort with no temperature; environment seeds are 42–45; the paper does not state its τ² version. `EvaluationType.ALL` at v0.2.0 makes no judge model call. Confirm the OpenRouter model IDs before the batch.

## Current execution

`adapters/tau2/agent.py` translates native messages/tools into the shared core. Its LLMAgent ancestry satisfies the old runner's construction branch. Native orchestration executes tools; `ExecutionChannel` matches each receipt to the suspended core call. `adapters/tau2/user.py` retains native UserSimulator policy, role flipping, tools, and stopping, using our Responses JSON transport. Each task/trial gets a fresh core directory.

The launcher is `experiments/RQ1/run_tau2.py`. Defaults: retail/airline/telecom, first task per domain, one trial, 80 native steps, 10 errors, 200 core calls per episode, environment seed 42. `--trials` increments the environment seed across repetitions. Every internal model call is counted. Core time is a fixed reference epoch; public domain policies supply business dates. Fresh episodes are supported; mid-episode replay requires restoration work.

## Next assignment

Freeze a full task selection and repetitions, user model/transport, budgets, agent model, source/data hashes, and evaluator version. The current CLI selects task prefixes; a named official split/selection manifest requires a small launcher extension. Verify the task IDs and counts from `get_tasks` before starting a batch.

Report native ALL reward/breakdowns, per-domain success, failures including infrastructure failures, and pass^k using the official definition and sufficient independent repetitions. Save every native simulation plus core/user audit, exact model traffic, usage, and source archive. Keep v0.2.0 results identified by version. A current-leaderboard comparison requires a separately pinned matching protocol and user configuration.

Current evidence: 5/6 trials over three developer-visible tasks; details in [evidence](evidence.md). The initial assignment is to expand evaluation with the existing bridge. [Core API](core.md) and [evaluation workflow](evaluation.md) define shared acceptance and artifacts.
