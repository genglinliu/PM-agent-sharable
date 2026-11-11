# Personal Agent: Core and Benchmark Workspace

Standalone collaborator workspace, exported on 2026-11-10. Open this folder as your
project root. Python 3.11 and uv are required for the core and bundled benchmarks.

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
