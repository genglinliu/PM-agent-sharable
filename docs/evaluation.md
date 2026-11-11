# Personal Agent Evaluation: RQs, Benchmarks, and Workflow

**November 10, 2026 · Collaborator brief.** Benchmark selection follows our [research agenda](references.md) and [source review](references.md). Status reflects the implementation and runs recorded on this date.

## 1. Research questions and benchmark priorities

Benchmarks are ordered within each RQ. The mapping reflects our research goals.

| RQ | Priority | Benchmark | Main capability tested | Our integration status |
| --- | --- | --- | --- | --- |
| **RQ1: Reliable fulfillment**, including coordination and revision propagation | 1 | [PM-Bench](https://github.com/genglinliu/PMBench) | Time/event intentions, recurrence, updates, cancellation | Integrated; full development week completed |
| RQ1 | 2 | [τ²-bench](https://github.com/sierra-research/tau2-bench) | Dialogue, policy compliance, tool execution, user cooperation | Integrated at v0.2.0; three-task smoke evaluation completed |
| RQ1 | 3 | [Gaia2](https://github.com/facebookresearch/meta-agents-research-environments) | Dynamic environments, waiting, time constraints, adaptation | Adapter planned |
| RQ1 | 4 | [AppWorld](https://github.com/StonyBrookNLP/appworld) | Transactions across applications and final state correctness | Reviewed; adapter pending |
| RQ1 | 5 | [ToolSandbox](https://github.com/apple-aiml-research/ToolSandbox) | Stateful tool dependencies and intermediate milestones | Reviewed; adapter pending |
| **RQ2: Latent needs and jointly formed intentions** | 1 | [HALO-Arena](https://github.com/CedricPei/HALO) | Whether, when, and how strongly to intervene | Adapter and evaluation of new responses planned |
| RQ2 | 2 | [ProActEval](https://github.com/AgentACE-AI/ProAct) | Anticipating needs and preparing during idle periods | Reviewed; adapter pending |
| RQ2 | 3 | [π-Bench](https://github.com/Simplified-Reasoning/Pi-Bench) | Implicit intentions, continuity across sessions, useful artifacts | Reviewed; adapter pending |
| **RQ3: Personal calibration through feedback** | 1 | [MemPABench](https://github.com/mempabench/mempabench) | Interaction preferences, context, feedback, preference changes | Full-agent integration planned |
| RQ3 | 2 | [DC-Bench](https://github.com/NimaVahdat/decision-context-benchmark) | Applying prior corrections in appropriate later contexts | Reviewed; adapter pending |
| RQ3 | 3 | [VitaBench 2.0](https://github.com/meituan-longcat/VitaBench-2.0) | Preference use and updates during task execution | Reviewed; adapter pending |
| RQ3 | 4 | [PAST-Bench](https://github.com/Gen-Verse/PAST-Bench) | Learning from experience across sessions | Reviewed; adapter pending |

Additional candidates: **iPrefBench** for history-based preferences and clarification; **JarvisBench** for attention coordination; **JARVIS-Bench** for needs inferred from life histories. Public release/access and evaluator availability require follow-up before scheduling runs. The [reference index](references.md) lists upstream sources for the selected candidates.

Coverage extensions: targeted tests for cross-task revision propagation (RQ1), interactive goal formation (RQ2), and longitudinal transfer of personal feedback (RQ3).

## 2. Standard workflow for a new benchmark

**Native benchmark runner → adapter → shared CoreAgent → native tools/messages → native evaluator.**

The core already contains our decision, Markdown memory, task, monitoring, and revision logic. ARE supplies the environment for Gaia2 and our Web sandbox. Each benchmark adapter binds its own environment directly to this core.

1. **Freeze the protocol.** Record upstream commit, dataset/split, grader, agent/user/judge models, prompts, seeds, and limits on steps, tokens, time, and internal model calls. Select the RQ and primary metric.
2. **Build the adapter.** Map public tools, messages, observations, clock, waiting, and termination into the core's environment interface. Return tool results by call ID. Preserve native permissions and consent. Keep task-solving decisions in the core and hidden labels, future events, and private user state in the runner/evaluator.
3. **Check the bridge offline.** Verify schema conversion, result/error delivery, single execution of writes, state boundaries, stopping, and evaluator invocation. Confirm the core receives only permitted observations.
4. **Run a small development batch.** Inspect complete trajectories and native scores. Fix integration failures, record changes, then freeze the implementation for the evaluation batch.
5. **Run the selected split.** Use the same tasks, user/judge configuration, and budgets across compared agents. Include the author's baseline where available; add a core ablation when measuring memory or monitoring benefits. Report task count, repetitions, failures, and uncertainty.
6. **Publish a reproducible result bundle.** Keep native scores plus latency, tokens, cost, and failure categories. Save exact prompts, requests/responses, tool receipts, memory changes, source/data hashes, and interrupted runs under `outputs/RQ<n>/<benchmark>/<run>_<LA timestamp>/`, with verified archives and restoration instructions.

Use fresh state per independent task/checkpoint; preserve state across sessions where the benchmark evaluates learning. Label development tasks and inspected material as developer-visible. Report each benchmark's native metric separately.

## 3. What this means for the next integrations

| Benchmark | Concrete integration | First validation | Scoring |
| --- | --- | --- | --- |
| **Gaia2 / RQ1** | Inject a core-backed agent through `ScenarioRunner`'s builder. Bind the runner's existing environment, public tools, notifications, simulated clock, wait, and stop semantics. | One execution, one time, and one adaptation scenario; then the fixed mini protocol. | Native `scenario.validate(env)`; report capability breakdowns and timeouts. |
| **HALO-Arena / RQ2** | Override the checkpoint agent hook. Feed the observed event prefix; translate core actions into native `inspect` and `final` commands, including `final: null` for no intervention. Start fresh per checkpoint. | Five checkpoints covering inspection, notification, preparation, execution, and no intervention. | Native execution results plus separate judgments of appropriateness, timing, and intensity for our new responses. Calibrate the judge with blind human review. |
| **MemPABench / RQ3** | Implement the full personal-agent facade; reuse native IX preference/consent/rendering services. Register our file memory and add checkpoint restore, history cutoffs, and isolated probe branches. | One user's accumulation timeline and probes; verify branch identity and unchanged persistent memory during read-only probes. | Native preference and behavior metrics, broken down by checkpoint and context. |

The main remaining engineering work is **Gaia2's event/time loop**, **HALO's new-response evaluation**, and **MemPABench's persistent state and probe restoration**. The current standalone core starts fresh episodes and records checkpoints; explicit cross-process restoration remains to be implemented.

## 4. Current evidence and next order

With `gpt-6-luna`, the shared core achieved **5/6 successful τ² trials** across three tasks and **61.7% Set-F1 on the 80-scene PM-Bench development week**. These establish working execution and scoring paths. The [run analysis](evidence.md) records exact configurations, failures, and artifacts.

Next: **expand the fixed τ² evaluation → integrate Gaia2 → integrate HALO with response scoring → integrate MemPABench**. Keep the shared core frozen during each comparison; version subsequent fixes and their evaluation batches.
