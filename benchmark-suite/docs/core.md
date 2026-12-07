# Shared core: implementation contract

November 12, 2026. See [the execution guide](evaluation.md) for the nine benchmark commands and protocol conditions.

The core is `src/prospective_control/runtime/core.py`. `AgentControl` is shared with the Web host. It owns task understanding, Markdown memory, planning, revision, monitoring and action control. It imports with ARE absent.

```python
from prospective_control.runtime.core import CoreAgent

core = CoreAgent(run_directory, environment, key_file, model="gpt-6-luna",
                 public_context={"policy": public_policy}, max_calls=200)
core.observe(delivered_user_text, source="native_user")
core.run_ready(stop_after_message=True)
core.close()
```

An environment implements `now() -> float`, `catalog(actor) -> list[dict]`, `execute(name, arguments, actor)` and `send_message(text)`. Tool capabilities carry name/app/description, argument schema, write classification and public permission/confirmation policy. Return JSON-serializable actual receipts. Dataclasses and nested native model values require adapter serialization.

`begin_session(history_cutoff=True)` retains persistent memory/tasks and hides the preceding raw conversation. `CoreAgent.restore(source, target, environment, key_file, history_cutoff=True, read_only_memory=True)` creates a separate checkpoint branch. `CoreAgent.resume(...)` rebinds a quiescent workspace already restored by a native runner. Both reject unresolved external effects. Model budgets and task state are preserved.

`NativeTurns` bridges native user/tool turns through `ExecutionChannel`. Execute one offered native tool exactly once and deliver its matching receipt. Native IX preflight deferrals in MemPABench are recorded separately from executed registry effects.

Memory is Markdown with progressive document/fragments/source access. History cutoffs apply to retained observations and source reads. Read-only probe memory prevents persistent document updates. Session-boundary tests verify source isolation and parent-branch independence.

Public policy context comes from the benchmark's public protocol. Hidden preferences, needs, labels, future schedules, oracle actions and scorer inputs remain runner-side. Synthetic tool delegation is scoped to the selected benchmark world.

Validation:

```bash
make setup-core
make test
bash experiments/RQ1/run_benchmark.sh tau2 --prepare-only
```

Native dependencies live in separate benchmark environments. Exact implementation/input snapshots, model traffic, tool effects, usage and failure states are retained for real evaluations. Review measured results using their recorded scope and source version.
