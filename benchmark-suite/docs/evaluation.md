# Shared-core evaluation: nine benchmark interfaces

Updated November 12, 2026 (America/Los_Angeles).

## Research questions and priorities

| RQ | Priority | Benchmark | Evaluation target |
| --- | --- | --- | --- |
| RQ1: reliable fulfillment, coordination and revision propagation | 1 | [PM-Bench](https://github.com/genglinliu/PMBench) | Prospective intentions, time/event cues, revision and cancellation |
| RQ1 | 2 | [τ²-bench](https://github.com/sierra-research/tau2-bench) | Policy-constrained transactions, dialogue and user cooperation |
| RQ1 | 3 | [Gaia2](https://github.com/facebookresearch/meta-agents-research-environments) | Changing application state, notifications, waiting and temporal constraints |
| RQ2: latent needs and jointly formed intentions | 1 | [HALO](https://github.com/CedricPei/HALO) | Useful intervention at lifecycle checkpoints; inspect, act, notify or stay silent |
| RQ2 | 2 | [ProActEval](https://github.com/AgentACE-AI/ProAct) | Anticipating subsequent needs and using idle search opportunities |
| RQ2 | 3 | [π-Bench](https://github.com/Simplified-Reasoning/Pi-Bench) | Discovering implicit intentions and producing useful answers and artifacts |
| RQ3: personal calibration | 1 | [MemPABench](https://github.com/mempabench/mempabench) | Learning interaction preferences, scoped autonomy, preference changes and checkpoint probes |
| RQ3 | 2 | [DC-Bench](https://github.com/NimaVahdat/decision-context-benchmark) | Applying previous decision corrections to later tasks |
| RQ3 | 3 | [VitaBench 2.0](https://github.com/meituan-longcat/VitaBench-2.0) | Retaining and updating preferences across a user's task sequence |

These benchmarks cover complementary parts of each RQ. Joint intention formation and sustained personal calibration also require dedicated environments and longitudinal evaluation.

## Start from a fresh checkout

Requirements: `uv`, Python 3.11/3.12 (uv can install them), Internet access for pinned public inputs, and an OpenAI key in a local text file. Pi-Bench additionally requires a running Docker daemon with Linux amd64 support. Its official image runs under Colima emulation on Apple Silicon. Default core model: `gpt-6-luna`; native simulated users/judges generally use `gpt-4.1`. Model names and actual requests are retained per run.

All commands run from the repository root. Set `KEY` to your own key-file path; keep the file outside version control.

```bash
KEY=/absolute/path/to/openai-key.txt

# Downloads, hash checks, isolated dependencies and native import validation.
# This command makes zero model calls.
bash experiments/RQ1/run_benchmark.sh halo --prepare-only

# Actual evaluation: preparation, shared-core rollout, native scoring, evidence archive.
bash experiments/RQ1/run_benchmark.sh halo --num-scenarios 1 --checkpoints 0 --key-file "$KEY"
```

Use the same launcher for every benchmark:

| Benchmark argument | Small real validation command after `run_benchmark.sh` | Expand scope |
| --- | --- | --- |
| `pmbench` | `pmbench --max-steps 2 --key-file "$KEY"` | Omit `--max-steps` for the bundled development week |
| `tau2` | `tau2 --domains retail --num-tasks 1 --trials 1 --key-file "$KEY"` | Select domains, tasks and repeated trials; default domains include retail, airline and telecom |
| `gaia2` | `gaia2 --categories execution --num-tasks 1 --key-file "$KEY"` | Select native mini categories and increase `--num-tasks`; `--data` accepts a local native Parquet split |
| `halo` | `halo --num-scenarios 1 --checkpoints 0 --key-file "$KEY"` | Increase scenario count/offset; `--checkpoints 0` runs every checkpoint in each selected scenario |
| `proact` | `proact --num-scenarios 1 --key-file "$KEY"` | Increase scenario count/offset; default uses the native conversation turn budget |
| `pibench` | `pibench --user researcher --tasks researcher_task_012 --key-file "$KEY"` | Select scored independent tasks or native task IDs in dependency order; context-only tasks can have N/A standalone scores |
| `mempabench` | `mempabench --acc-range 14-15 --key-file "$KEY"` | Use `--acc-range` or native `--acc-list` for the desired timeline; selected cut points determine which official probes run |
| `dcbench` | `dcbench --scenarios basic_format_table --runs 1 --key-file "$KEY"` | Use `--scenarios all` and repeated runs for the native paired suite |
| `vitabench` | `vitabench --num-users 1 --max-subtasks 2 --key-file "$KEY"` | Omit `--max-subtasks` for a full user sequence; increase users/offset |

Append `--prepare-only` to validate preparation without calling a model. Use `--help` for the adapter's exact selection and budget flags. A selected prefix is recorded explicitly in configuration.

The seven new integrations use immutable repository commits and file hashes under `environments/benchmarks/`. Public dataset manifests pin Hugging Face revisions and individual SHA-256 hashes. Gaia2 preparation includes its official filesystem. The launcher creates `.venv-gaia2`, `.venv-native-benchmarks`, or `.venv-vita`; PM-Bench and τ² retain `.venv-rq1`. Python/dependency locks and native source snapshots identify the actual runtime.

## Architecture and implementation contracts

`src/prospective_control/runtime/CoreAgent` is the shared policy, memory and task controller. It can run with ARE absent. Its environment port provides only `now`, `catalog`, `execute` and `send_message`. Environment-specific code lives in `adapters/<benchmark>/`; launchers live under `experiments/RQ1`, `RQ2` and `RQ3`.

- `observe(...)` delivers public dialogue or an obtained observation with provenance.
- `run_ready(...)` executes currently eligible reasoning, memory, tools and communication.
- `begin_session(history_cutoff=True)` starts a native conversation boundary while retaining persistent memory and task state.
- `restore(...)` forks a quiescent checkpoint into a new directory. `resume(...)` rebinds an independently restored native workspace. Unresolved tool effects require reconciliation.
- Read-only probe memory rejects persistent Markdown changes. History cutoffs also restrict source reads and retained observations.
- `NativeTurns` bridges one outstanding tool call to a native runner. The native runner executes that call and returns its matching receipt before reasoning continues.

Adapters expose public policies, delivered messages, allowed tool schemas and actual results. Simulator personas, hidden needs/preferences, future events, oracle traces and grading rubrics stay in runner-side state. Native protocol services enforce execution and rendering; task-solving decisions come from the shared core.

| Adapter | Native execution and evaluation retained |
| --- | --- |
| PM-Bench | Pinned bundled runtime, public channel views, actual action handles and native activity scoring |
| τ² | Native orchestrator, domain tools, simulated-user actions, policy and reward evaluation |
| Gaia2 | Native scenario preprocessing, graph judge, event/turn triggers, clock and notification delivery; model latency maps to a recorded native fixed-time setting |
| HALO | Native public checkpoint view, inspection/final commands, isolated state effects and automatic checkpoint judge |
| ProActEval | Native fact store, user simulator, need-coverage judge and metric formulas; the core receives public idle opportunities and chooses searches/interventions |
| π-Bench | Native user/hidden-intent lifecycle, AppWorld MCP, Nanobot filesystem/shell/web tools, checklist and proactiveness evaluators; core policy runs outside the tool containers |
| MemPABench | Native run plan, state server, IX selection/rendering, consent holds/releases, forced events, checkpoint cloning, read-only probes, judge packing and evidence validation |
| DC-Bench | Native scenarios, seed/correction traces, fixtures/tools, paired control/treatment orchestration and rubric judge |
| VitaBench | Native personalization orchestrator, public interaction histories, service tools, user simulator and trajectory scoring |

## Recorded conditions that affect comparisons

- HALO's automatic judgments retain the upstream human-calibration requirement. Human calibration is pending.
- ProActEval uses a named `shared_core_native_search_single_idle` condition. It supplies one recorded idle opportunity per turn and a bounded native external search budget. Its native embedding model is pinned separately. Model seeds unsupported by the API are recorded as unsent.
- Pi-Bench pins the official Docker image by digest. A public-workspace tool container is isolated from the private user/grading files; AppWorld runs in a separate synthetic-world container. The native Brave search tool reports a missing Brave key; public web fetching remains available. Supply a compatible search configuration before comparisons that require that backend. Native conversation status `SUCCESS` and checklist/proactiveness scores are recorded separately.
- MemPABench uses `prospective_control_file`, with shared-core Markdown persistence and native IX execution services. Preparation pins all four released personas; `--persona-id` selects one. Author-side memory consolidation is disabled. The OpenAI text judge runs the exact upstream rubric, prompt assembler and evidence checks; its judge identity is recorded separately from the upstream reference Gemini judge. Complete E1–E4 aggregation requires the full 33-probe suite. A selected-probe run reports its native IX/text faces and coverage.
- DC-Bench branches a fresh control and a history-cutoff treatment after public correction capture. Old dialogue is hidden at the query boundary; learned core memory is retained.
- VitaBench preserves per-user memory across native subtask boundaries. `--max-subtasks` records a sequence prefix; omit it for a full sequence.

## Evidence, verification and collaborator workflow

Actual runs are stored under `outputs/RQ<n>/<benchmark>_core/core_YYYY_MM_DD_HH_MM_SS/`. Each contains configuration, versions, usage, scores and an `artifacts.json` restoration pointer. Verified compact archives retain requests/responses, tool effects, conversation traces, memory revisions, native results and failures. `source_snapshot.json` identifies the implementation used at launch. API token counts are recorded; provider prices unavailable to the runner remain unknown.

For a new adapter change:

1. Prepare its pinned native environment and verify public/hidden input boundaries.
2. Run targeted offline checks for receipt identity, execution count, time/session boundaries and scoring inputs.
3. Run a small paid native episode and inspect the raw transcript, state effects and native score.
4. Fix protocol errors, preserve failed runs and freeze a new implementation before comparisons.
5. Expand task/user coverage and repeated seeds/trials. Diagnose capability failures separately from transport or evaluator errors.

The November 12 implementation has real native runs across the nine selected benchmarks. Coverage consists of small development validations, selected probes/checkpoints and sequence prefixes; the local analysis document lists the exact run scope and completion status. Full benchmark sweeps and controlled training comparisons follow after the integration checks.
