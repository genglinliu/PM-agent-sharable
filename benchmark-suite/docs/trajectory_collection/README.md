# Training gym and rollout collection

The collection goal is to produce as many Claude CoreAgent rollouts as practical across the ten training benchmarks below. Aim to cover every task available through the pinned public inputs and supported native runners. Start with one scored rollout per benchmark. Then expand the selection and report coverage against the eligible task list. [GPT-6 Luna reference rollouts](../../examples/gpt-6-luna/README.md)

## How the gym works

The campaign reads a versioned manifest. Each entry specifies a benchmark, a candidate task, the native runner arguments, and the output directory. The scheduler prepares the environment, starts the runner, and records the result. If a candidate fails or produces no score, the scheduler keeps the attempt and tries the next candidate. Each benchmark stops after reaching its requested number of scored rollouts. [Candidate manifest](../../environments/benchmarks/training_gym_one.json)

Each native runner connects CoreAgent to the benchmark's observations, tools, event clock, and stopping rules. CoreAgent owns decisions, persistent memory, and action control. The native environment executes actions and provides receipts. The native scorer measures the result. The simulator and grader use their own inputs and model settings. Private labels, future events, and grader inputs stay outside the acting agent's context.

The examples included here were collected with **GPT-6 Luna (`gpt-6-luna`) as the acting CoreAgent model**, through the OpenAI Responses API. Simulator and judge models vary by benchmark. Their settings are in the run configurations. The ten examples establish that the native paths produced recoverable scored rollouts. A score of zero can still be a complete rollout. [Example index and scores](../../examples/gpt-6-luna/README.md)

## Training and evaluation scope

| RQ | Training benchmark | What the runner covers | How to expand beyond the default candidates |
| --- | --- | --- | --- |
| RQ1 | PM-Bench (`pmbench`) | Monitor changes and fulfill ongoing commitments across a synthetic workweek. | Increase `--max-days` or `--max-steps` within the pinned week. Keep the earlier scenes when they establish state for later scenes. |
| RQ1 | τ²-bench (`tau2`) | Complete customer-service tasks with native tools and a simulated user. | Use `--domains` and `--num-tasks` for a broader selection, or `--task-ids` for an explicit list within one domain. Use `--trials` for repeats. |
| RQ1 | Gaia2 (`gaia2`) | Execute tasks in a native multi-app environment as new events arrive. | Use `--categories` with `--task-ids` or `--num-tasks` for the mini split. Use the native `--full` path for a separately scoped full-split campaign. |
| RQ2 | HALO (`halo`) | Decide whether intervention is useful at a scenario checkpoint. | Use `--offset`, `--num-scenarios`, and `--checkpoints` to build batches. `--all` selects the published scenarios and checkpoints. |
| RQ2 | ProActEval (`proact`) | Infer useful next steps and respond as the user reveals more information. | Enumerate the pinned scenario catalog with `--offset` and `--num-scenarios`. |
| RQ2 | π-Bench (`pibench`) | Clarify hidden user needs and complete tasks with native tools. | Select a persona with `--user` and tasks with `--tasks`. Include the required task chain for checklist scoring. |
| RQ3 | MemPABench (`mempabench`) | Retain feedback across sessions and apply it in later decision probes. | Vary `--persona-id` and use `--acc-range` or `--acc-list`. Keep the accumulation history and eligible native probes together. |
| RQ3 | DC-Bench (`dcbench`) | Apply corrections in later contexts using a matched control and treatment. | Use `--scenarios all` or list scenario IDs. Keep both native arms and use `--runs` for repeats. |
| RQ3 | VitaBench 2.0 (`vitabench`) | Personalize a sequence of tasks for each user. | Batch users with `--offset` and `--num-users`, or use `--all-users`. Preserve the native subtask order. |
| RQ3 | JARVIS-Bench (`jarvisbench`) | Use replayed user history to predict survey choices. | Use `--questions` with `--arm core_replay` and record `--history-days`. The current package supports a released-user text replay. Report that scope. |

**RQ1** studies reliable fulfillment, including coordination and revision propagation. **RQ2** studies latent needs and jointly formed intentions. **RQ3** studies personal calibration from feedback.

**VibeLifeBench is reserved for evaluation.** Keep its prompts, trajectories, and grader feedback out of training and training-set selection. It is outside the default collection command. Our earlier VibeLifeBench runs were developer-visible diagnostics. Report that prior exposure if you use the same tasks for evaluation. [VibeLifeBench runner and setup](../../environments/vibelifebench/README.md)

## Prepare and start sampling

Use Python 3.11 or later, `uv`, Git LFS, and a running Docker daemon with the CLI on `PATH`. The native launchers install their own pinned dependencies and fetch public inputs. π-Bench requires its pinned AppWorld image. Its preflight prints the image to pull if it is missing. From the repository root, update your checkout and preview the collection plan.

```bash
git switch main
git pull --ff-only
git lfs install
make training-gym-one ARGS="--plan --samples-per-benchmark 2 --sampling-seed 42"
make training-gym-one ARGS="--prepare-only"
```

The preflight makes no model calls. The commands below use the shipped OpenAI backend and make live calls. Supply an absolute path to a local key file. The first command tries one benchmark. The second aims for two scored rollouts in each of the ten benchmarks.

```bash
make training-gym-one ARGS="--only tau2 --model gpt-6-luna --key-file /absolute/path/to/openai-key.txt --jobs 1"
make training-gym-one ARGS="--model gpt-6-luna --key-file /absolute/path/to/openai-key.txt --jobs 4 --samples-per-benchmark 2 --sampling-seed 42"
```

The shipped manifest contains two or three candidates per benchmark. `--sampling-seed` shuffles that pool and records the order. It does not seed model sampling. A target is a stopping rule. When the pool runs out, the report shows the actual count.

For a larger collection, copy the candidate manifest to a new file under `benchmark-suite/environments/benchmarks/`. Keep the ten training benchmark IDs. Add one entry per native task or stateful task sequence, with a unique entry `id`, the native `benchmark` ID, its `rq`, output folder, and exact `args`. Use the table above to select units. Preview the full manifest and record the intended task denominator before starting. Cover distinct tasks before repeating them. Keep dependent sessions and checkpoints in order. For a batch, pass `--manifest environments/benchmarks/<file>.json` within `ARGS`; this path is relative to `benchmark-suite/`. The native runner is also available inside `benchmark-suite/` as `bash experiments/RQ1/run_benchmark.sh <benchmark> --help`.

To attempt every listed entry, omit `completion_goal` and `attempt_timeout_seconds` from the new manifest. Run it without the sample-count and sampling-seed flags. In this mode the scheduler attempts the full list, including later entries in a benchmark that already produced a scored rollout. Keep bounded native batches and record the task IDs of every completed and incomplete episode.

## Run Claude as the acting agent

Claude Code can run the shell commands and monitor a campaign. The acting model is the client inside CoreAgent. The shipped `benchmark-suite/` sends acting requests to OpenAI Responses, even if the commands are started from Claude Code. A Claude model ID passed to the current `--model` flag still goes to the OpenAI client. [Suite model client](../../src/prospective_control/agent.py) · [CoreAgent model lifecycle](../../src/prospective_control/personal_world/model.py)

Before starting the Claude collection, implement or connect a Claude backend in **`benchmark-suite/`**. The repository root has a Bedrock client used by the ARE gym. It is a reference implementation for the structured decision and audit interfaces. The multi-benchmark suite has its own runtime and does not import that client. [Root Bedrock client](../../../src/prospective_control/bedrock.py)

1. Add provider selection to the suite launch path and route CoreAgent's model client to Claude through Anthropic or Bedrock. Use the appropriate local credentials. Preserve the same acting backend when a benchmark restores a checkpoint or starts a branch. Record both model ID and provider in the run configuration.
2. Keep the structured decision contract in `Model.decide`. Pass the same public context and decision schema, parse the Claude response into a decision object, and validate it locally before executing tools. Preserve response IDs, usage, raw responses, errors, and causal links. Record refusals and truncated responses as they occur. Keep keys and request headers out of the trace.
3. Keep simulator and judge models explicit. For the first matched collection, keep their existing settings where available. Some native simulators and judges still need an OpenAI key, including the τ²-bench user and the π-Bench user and judge. Review direct OpenAI client calls separately. For example, JARVIS-Bench's optional `whole_history` baseline has its own client. The training selection uses its `core_replay` arm. [τ²-bench user adapter](../../adapters/tau2/user.py) · [π-Bench runner](../../experiments/RQ2/run_pibench.py) · [JARVIS-Bench runner](../../experiments/RQ3/run_jarvisbench.py)
4. Run a Claude smoke test on one candidate per benchmark. Inspect the raw request and response records to confirm which provider acted, confirm that the native grader completed, and restore one trace from its archive. Once this works across the ten benchmarks, freeze the implementation and expand the collection. Use distinct campaigns for GPT-6 Luna and Claude.

## Find, restore, and hand off the results

The root Make target runs inside `benchmark-suite/`. Paths below are relative to that directory. The launcher prints `CAMPAIGN_DIR` and `REPORT`.

| Location | Contents |
| --- | --- |
| `outputs/RQ2/training_gym/gym_<LA timestamp>/` | Campaign manifest reference, selected candidates, `summary.json`, `report.html`, and per-attempt logs. `scored_entries` lists the scored candidates for each benchmark. |
| `outputs/RQ<n>/<benchmark>/<run>_<LA timestamp>/` | Native configuration, scores, usage, and `artifacts.json`, which points to the full trace. |
| `archive/outputs/RQ<n>/<benchmark>/` | Verified run archives and restoration manifests. These contain the original observations, tool calls and receipts, model traffic, and other native artifacts. |
| `archive/code/experiment_source_snapshots/` | Content-addressed source and replay dependencies linked from the runs. |

To verify or restore the shipped τ²-bench example, first make sure the Git LFS files are present. Then use the restoration tool from `benchmark-suite/`.

```bash
git lfs pull --include="benchmark-suite/archive/outputs/**"
cd benchmark-suite
python3 experiments/RQ2/manage_artifacts.py verify \
  --manifest archive/outputs/RQ1/tau2_core/core_2026_12_07_00_18_53.manifest.json
python3 experiments/RQ2/manage_artifacts.py restore \
  --manifest archive/outputs/RQ1/tau2_core/core_2026_12_07_00_18_53.manifest.json \
  --destination /tmp/pm-agent-rollout-review
```

Resume a campaign with its original manifest, selection, and source version. Repeat `--only` if the campaign selected a subset and `--manifest` if it used a custom manifest. Add `--retry-failed` only when you mean to try failed candidates again.

```bash
make training-gym-one ARGS="--resume outputs/RQ2/training_gym/<campaign> --key-file /absolute/path/to/openai-key.txt --jobs 4"
```

Preserve failures and interruptions with their logs. At handoff, report the acting model and provider, task coverage per benchmark, native scores and denominators, usage, archive links, and any gaps. Keep raw rollouts for review before converting them into training examples.
