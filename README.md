# Personal Agent: Core and Benchmark Workspace

Standalone collaborator workspace, exported on 2026-11-10. Open this folder as your
project root. Python 3.11 and uv are required for the core and bundled benchmarks.

## Collect trajectories across ten benchmarks

Use the [trajectory collection handoff](benchmark-suite/docs/trajectory_collection/README.md) to set up the gym, inspect ten GPT-6 Luna examples, and prepare the Claude collection. VibeLifeBench is reserved for evaluation.

The [standalone benchmark suite](benchmark-suite/README.md) provides the native rollout runners and preserves the original ARE gym entry point. Preview the configured candidate order without calling a model.

```bash
make training-gym-one ARGS="--plan --samples-per-benchmark 2 --sampling-seed 42"
```

To collect trajectories, supply an absolute key-file path. The default target is one scored trajectory per benchmark. The suite advances to the next candidate after a failure and records candidates and final coverage under `benchmark-suite/outputs/`.

```bash
make training-gym-one ARGS="--key-file /absolute/path/to/key.txt --jobs 4 --samples-per-benchmark 2 --sampling-seed 42"
```

## Start here

```bash
make setup-core
make test
```

Read [the evaluation playbook](docs/evaluation.md) for RQ1–3 and benchmark priorities,
[the development guide](docs/README.md) for assignments, and
[the core API](docs/core.md) for implementation contracts.

| Workstream | Specification | Status |
| --- | --- | --- |
| Gaia2 / RQ1 | [Gaia2](docs/gaia2.md) | Implement native scenario/time adapter |
| HALO-Arena / RQ2 | [HALO](docs/halo.md) | Implement checkpoint adapter and response scoring |
| MemPABench / RQ3 | [MemPABench](docs/mempabench.md) | Implement full-agent facade, IX and probe restoration |
| τ² / RQ1 | [τ²](docs/tau2.md) | Existing adapter; expand evaluation |
| PM-Bench / RQ1 | [PM-Bench](docs/pmbench.md) | Existing adapter and full development week |

Each specification includes versions, upstream interfaces, files to change,
validation and required launch commands. Commands marked as required interfaces
are deliverables for the assigned implementation. [Current evidence](docs/evidence.md)
separates implemented paths from planned integrations.

## Existing benchmarks

```bash
# Preparation installs dependencies; zero model calls.
bash experiments/RQ1/run_core_benchmark.sh tau2 --prepare-only
bash experiments/RQ1/run_core_benchmark.sh pmbench --prepare-only
# Paid smoke evaluation; provide your own key file.
bash experiments/RQ1/run_core_benchmark.sh tau2 --num-tasks 1 --trials 2 --key-file /absolute/path/to/key.txt
bash experiments/RQ1/run_core_benchmark.sh pmbench --max-steps 2 --key-file /absolute/path/to/key.txt
```

The key file contains an OpenAI API key. The client reads `--key-file`. Defaults
use gpt-6-luna with OpenAI Responses strict JSON; choose a compatible `--model` and,
for τ², `--user-model`. Model use is recorded in every run.

### Claude models on AWS Bedrock

The backend is chosen from each model ID. IDs containing `anthropic.` (for
example `global.anthropic.claude-sonnet-5-5` or `us.anthropic.claude-opus-5-5`)
and `arn:aws:bedrock:` ARNs use the Bedrock Converse API. Every other ID uses
OpenAI. Agent and τ² user models may mix backends. `--key-file` is read only when
an OpenAI model is used.

AWS credentials and region come from the machine's standard AWS chain:
`AWS_PROFILE`, `AWS_REGION`/`AWS_DEFAULT_REGION`, `~/.aws/config`, or the
instance/IAM role. Nothing account-specific is stored in this repository.
Select a named profile per command with, for example, `AWS_PROFILE=research bash ...`.
`.venv-rq1` already includes boto3. For other environments, install the
optional extra with `uv pip install -e ".[bedrock]"`.

```bash
bash experiments/RQ1/run_core_benchmark.sh pmbench --max-steps 2 \
  --model global.anthropic.claude-sonnet-5-5
bash experiments/RQ1/run_core_benchmark.sh tau2 --num-tasks 1 --trials 2 \
  --model global.anthropic.claude-sonnet-5-5 --user-model gpt-6-luna \
  --key-file /absolute/path/to/key.txt
```

Bedrock calls use Converse native structured output (`outputConfig.textFormat`
with the requested JSON schema). Bedrock compiles enforced schemas into a
size-limited grammar, and the core agent's compact protocol schema exceeds it
("The compiled grammar is too large", or more than 16 union-typed parameters). For such schemas the client offers the
schema as one non-strict tool with tool choice `auto` (current Claude models do
not support forced tool choice). Every reply is still validated with jsonschema,
and invalid replies go through the core's existing rejection-and-repair loop.
`reasoning_effort` (default `low`) is sent as `outputConfig.effort`. Each
`model.response` records `provider` and `structured_output`
(`enforced` or `unenforced_tool_schema_too_complex`).

## Personal-agent training gym

Run a resettable ARE calendar and mail scenario with two live CoreAgent rollouts.
See the [training gym guide](docs/training_gym.md) for setup, scores and trace restoration.

## Optional Web environment

```bash
make setup-web
make web ARGS="--key-file /absolute/path/to/key.txt"
# Bundled daily-price replay:
make web-replay ARGS="--key-file /absolute/path/to/key.txt"
make test-web
```

Open http://127.0.0.1:8767/, create a workspace, grant app access, and start the
assistant. Web dependencies, including ARE, stay in `.venv-are-poc`. Core checks
use `.venv-core`; native benchmark launchers use `.venv-rq1`. Installing a new
benchmark may require its own Python/dependency environment as specified.

The Web environment includes ordinary applications, simulated Bank/Brokerage,
Markdown memory, tasks, scoped permissions, and an optional Cloudflare tunnel.
`make web-mobile` requires cloudflared and produces a public URL with no login.
Account actions have local simulated effects. See [demo](docs/DEMO.md) and
[financial data notes](data/finance/README.md). English is the default language;
multilingual conversation remains supported.

## Layout and reproducibility

- `src/prospective_control/runtime/`: shared agent API and control.
- `src/prospective_control/human_workspace/`: shared implementation helpers and optional Web host.
- `adapters/`: native environments and protocol bridges.
- `experiments/RQ1/`, `RQ2/`, `RQ3/`: benchmark launchers, added per assignment.
- `environments/`: version/hash manifests and dependency locks; `data/`: bundled public fixtures.
- `tests/`: core and optional Web/benchmark checks.

Run artifacts live under `outputs/RQ<n>/<benchmark>/<run>_<LA timestamp>/`.
Keep exact model traffic, native traces, scores, usage, failures and source/data
snapshots; archive restoration instructions are recorded per run. Personal Web
state and routine checks are local by default. Keys, personal workspaces, existing
experiment trajectories, environments, caches and Git history are excluded.

[SOURCE_MANIFEST.json](SOURCE_MANIFEST.json) records delivered/source hashes and
export transformations. [References](docs/references.md) and
[upstream source hashes](docs/BENCHMARK_SOURCES.json) are included locally.
