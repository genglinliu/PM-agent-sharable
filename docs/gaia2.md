# Gaia2 Integration Specification — RQ1

**Status:** implementation assignment. Shared prerequisites: [core API](core.md), [evaluation workflow](evaluation.md).

## Target and sources

Evaluate reliable execution, time constraints, waiting, and adaptation to environmental changes. Pin ARE commit `a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4` and the selected Gaia2 dataset revision. Use the Python ScenarioRunner route. Relevant upstream sources:

- [Evaluation protocol and dataset selection](https://github.com/facebookresearch/meta-agents-research-environments/blob/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4/docs/user_guide/gaia2_evaluation.rst).
- [ScenarioRunner](https://github.com/facebookresearch/meta-agents-research-environments/blob/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4/are/simulation/scenario_runner.py) and [agent builder](https://github.com/facebookresearch/meta-agents-research-environments/blob/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4/are/simulation/agents/agent_builder.py).
- [Default agent: clock, notifications, generation time, stop handling](https://github.com/facebookresearch/meta-agents-research-environments/blob/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4/are/simulation/agents/default_agent/are_simulation_main.py).

## Implementation contract

1. Inject a builder through `ScenarioRunner(agent_builder=..., agent_config_builder=...)`. Implement builder `list_agents/build` and a `RunnableARESimulationAgent` exposing `run_scenario(scenario, notification_system, initial_agent_logs) -> AgentExecutionResult`.
2. Bind the **running environment supplied by the runner**. Expose `scenario.get_tools()`, public `additional_system_prompt`, clock/timezone, and delivered notifications through the core environment interface. Execute AppTool calls and user-facing messages through native APIs.
3. Drive `env.time_manager`, pause/resume, native wait, and notification delivery according to the default agent's semantics. Explicitly record simulated generation-time settings. Wake the core for delivered inputs and due internal work, respecting the native time/turn budget.
4. Honor native stop notifications and produce native agent logs/results for success, failure, interruption, and budget exhaustion. Let ScenarioRunner invoke `scenario.validate(env)` after execution.

The adapter may inspect scenario machinery to configure execution; the core receives the public view only. Future event times, validation conditions, scenario identity/provenance, and run horizon stay on the host side. Set `oracle=False` for scored agent runs.

## Files and launch contract

Create `adapters/gaia2/{agent,builder,capabilities,clock}.py`, `environments/gaia2.json`, and `experiments/RQ1/run_gaia2.py`. Isolate ARE dependencies in a dedicated environment. Add a shell entry point with this interface:

```bash
# Required interface to implement; these commands become available with the adapter.
bash experiments/RQ1/run_gaia2.sh --prepare-only
bash experiments/RQ1/run_gaia2.sh --selection environments/gaia2_development.json \
  --key-file /absolute/path/to/key.txt --model gpt-6-luna
```

`--prepare-only` resolves and hashes the selected public dataset/tasks and configuration with zero model calls. The selection manifest must state dataset revision, split, scenario IDs, capability groups, and repetitions. Preserve upstream data-loading and scoring semantics; inspect the pinned guide for exact dataset names and capability aggregation.

## Acceptance and evaluation

- Offline: tool schemas, messages, clock progression, waiting, notification order, stop handling, and native validator invocation.
- Development: one execution, one time, and one adaptability scenario; inspect effects and event timing.
- Evaluation: fixed mini selection and the guide's corresponding aggregation; expand to validation after the bridge is stable. Record noise/agent-to-agent settings and report capability groups separately.
- Report native validation rates, failures/timeouts, simulated elapsed time, model calls/tokens, and invalid calls. Retain old actions still executed after a delivered revision as an additional diagnostic.

Done means a clean standalone checkout can prepare and launch the selection with one command, validate through the native scorer, and restore all trace/source archives. Include tests, a dependency lock, exact data/version hashes, and an English result note. Keep shared-core changes generic and documented.
