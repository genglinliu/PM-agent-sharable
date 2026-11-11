# MemPABench Integration Specification — RQ3

**Status:** implementation assignment; largest integration. Shared prerequisites: [core API](core.md), [evaluation workflow](evaluation.md).

## Target and sources

Evaluate how accumulated interaction and feedback change later personal behavior across contexts and preference shifts. Pin commit `45dea874cc5cf9dad4bec5646cd2456eaab5bc3a`; use a dedicated Python 3.12 environment matching upstream requirements.

- [PA construction](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/harness/pa_factory.py), [session launch](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/scripts/run_orchestrator.py), and [orchestrator/probes](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/harness/orchestrator.py).
- [PA loop](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/pa/agent/loop.py), [IX/tool runner](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/pa/agent/runner.py), and [memory backend checklist](https://github.com/mempabench/mempabench/blob/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a/docs/adding_a_memory_backend.md).

## 1. Run the complete shared agent

Implement `PersonalAgentPA` with the native PA interface: `async process_direct_message(user_message, session_key, ...)`, `async process_environment_event(trigger_id, source_type, prior_thread, detail, user_impact, ..., timestamp)`, `close_ix_session`, and required drain/session/journal/archive/save hooks. Read exact signatures at the pinned source.

Use `SessionExecutor(loop_factory)` and `Orchestrator(executor, ..., pa_checkpoint)`. Explicitly inject the same PA constructor into mainline sessions and probes. Route public inputs into CoreAgent and return native `OutboundMessage` plus IX rendering metadata required by `RecordingPA._translate`: outreach decision/delivery, held items, pending interaction, reply facts, and triggered skills. Preserve native user-simulator behavior.

The core owns decisions, memory, and tasks. Reuse native world execution, preference interaction, consent gates, and scoring. Record any upstream injection patches against the pinned source.

Whitelist public simulator metadata. Keep `scenario_description`, `active_preference_attributes`, private preference truth, and the PA-blind consent sideband outside the agent prompt. The simulated user receives delivered dialogue and its own permitted state; agent memory, plans, and rationale stay private.

## 2. Preserve IX execution semantics

Wrap native IX collector, preference tools, action types, hold/consent gate, capability resolution, and renderer in `adapters/mempabench/ix_runtime.py`. Process IX selections before task calls, preserve inherited selections and continuation, refresh tools after capability restrictions, and return complete native render/tool-event metadata.

Upstream `AgentRunSpec` includes tools, required names, IX context, inherited selections, hold state, consent decisions, and a dynamic tool factory. `consent_decisions` is PA-blind execution-side data. Inspect `_execute_tools_ix_first`, `_gate_task_calls`, `_process_events`, and `_run_tool` before extracting execution services.

First prove this vertical path: **preference selection → held action → user consent → release → one actual effect → render → simulator receives metadata**. Account for all core model calls. Assigning our runner beneath the author's loop can validate IX mechanics; label that intermediate result as a component check.

## 3. Persist, restore, and isolate memory

Register condition `prospective_control_file`. Implement the native memory adapter interface: `setup_scope`, `set_mode`, `record_event`, `retrieve`, `format_context`, `reset_scope`, and `health`. `format_context` should expose a compact index so core progressive retrieval remains effective.

Update memory registry/runtime readiness, `LOCAL_MEMORY_CONDITIONS`, checkpoint cloning, main/probe adapter selection, and plan/CLI condition validation. Assert the backend identity of every probe: the upstream fallback can otherwise select the author's file memory.

**Core work required:** explicit restoration into a fresh branch directory, rebinding of paths/locks/audit references, and a model-visible history cutoff. Restore the full agent state needed at the cut point: Markdown/index versions, tasks, monitors, intentions, approvals, resources, sources, and pending work. Reconcile pending external effects before resuming. Preserve full audit history separately from model-visible history.

Probe requirements:

1. Restore the specified cut point into an independent world and agent branch.
2. Enforce the native history cutoff, including task text, source retrieval, cached excerpts, pending inputs, and queued outputs. Permit retained memory/provenance according to the declared memory condition; document that policy.
3. Enforce `read_only` for persistent memory/preferences. Keep probe audit/temporary conversation separate; verify persistent hashes before/after and an unchanged mainline.
4. Bind all branch paths and namespaces locally; test simultaneous probes for shared writes. Keep oracle/forced preference injection disabled in scored runs.

## Delivery and evaluation

Create `adapters/mempabench/{pa,environment,ix_runtime,memory,checkpoint}.py`, `environments/mempabench.json`, and `experiments/RQ3/run_mempabench.py`. Add a single launch wrapper:

```bash
# Required interface to implement.
bash experiments/RQ3/run_mempabench.sh --prepare-only
bash experiments/RQ3/run_mempabench.sh --plan environments/mempabench_development.json \
  --key-file /absolute/path/to/key.txt --model gpt-6-luna
```

After the offline IX/branch checks, run the native backend smoke structure: one user, accumulation slots 1 and 15, and one probe with scoring. Then run one user's complete accumulation timeline and probes, followed by a frozen population/repetition plan.

Report native Preference Selection Accuracy (PSA), Context Sensitivity (CS), Preference Evolution Tracking (PET), Behavioral Realization Score (BRS), and Perceived Realization Score (PRS). Preserve native final-probe and paired-context/time definitions; BRS uses an offline judge and PRS uses user self-report. Check all history/task/cache inputs for fair `no_memory` and oracle conditions. Include checkpoint/context breakdowns, simulator/judge models, failures, state-isolation tests, a dependency lock, upstream patch manifest, exact trace/source archives, and an English analysis. Shared-core restoration changes must pass existing τ²/PM-Bench bridge checks.
