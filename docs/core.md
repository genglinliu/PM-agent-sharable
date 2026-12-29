# Shared Core API and Adapter Contract

## Setup and first check

From this repository root, install Python 3.11 and uv, then run:

```bash
make setup-core
make test
```

`make setup-core` installs the editable package, jsonschema and tiktoken, with their pinned transitive dependencies in `environments/core_requirements.lock.txt`. Core checks run without ARE or an API key. Optional native τ² and Web checks use their own environments. Paths below are relative to this folder.

## Actual API

Implementation: `src/prospective_control/runtime/{core,ports,execution,control,schema}.py`.

```python
from prospective_control.runtime.core import CoreAgent

core = CoreAgent(
    directory=run_dir / "core",        # fresh directory for this episode
    environment=environment,
    key_file=key_file,                 # caller's external OpenAI key file
    model="gpt-6-luna",
    public_context={"policy": public_policy, "protocol": public_protocol},
    max_calls=200,
)
try:
    core.observe(user_text, role="user", native_id=message_id, source="benchmark.user")
    core.observe(public_notice, role="observation", native_id=notice_id,
                 source="benchmark.notification")
    status = core.run_ready(max_decisions=30, stop_after_message=True)
finally:
    core.close()
```

Supply actual delivered messages in the appropriate branch; each `observe` call appends a new event. `run_ready` services eligible tasks and decisions and returns `status`, `next_due`, and resource usage. The host advances time and calls it again when appropriate. `max_decisions` bounds one delivery; `max_calls` bounds the episode. Exceeding a limit raises an error that the launcher records.

`checkpoint()` records current state. `CoreAgent.restore(source, directory, environment, key_file, ...)` forks a closed, quiescent checkpoint into a fresh directory. The caller restores the native world and supplies the same model and public context. Copied audit history, workspace memory and authorization remain available in the fork. The core rejects fresh construction in a nonempty audit directory.

## Environment interface

| Method | Required behavior |
| --- | --- |
| `now() -> float` | Current public Unix timestamp; use the native clock and record its semantics. |
| `catalog(actor) -> list[dict]` | Currently available public capabilities; refresh availability as the native protocol changes. |
| `execute(name, arguments, actor)` | Execute through the native owner once; return its JSON-compatible result or raise its actual error. |
| `send_message(text)` | Deliver through the native message channel and return a delivery receipt. |

Optional `decision_complete()` ends the current native decision after an output; optional `can_service_tasks()` gates task servicing during protocol phases. Defaults are false and true, respectively. The host owns future wakeups; `next_due` reports the agent decision wakeup and is not a complete task/event scheduler.

Each catalog entry follows this shape:

```python
{
    "name": "Notes.read", "app": "Notes", "description": "Read a public note",
    "arguments": {"type": "object", "properties": {"id": {"type": "string"}},
                  "required": ["id"], "additionalProperties": False},
    "write": False, "requires_permission": False,
    "confirmation_policy": "none", "native_roles": ["app"],
    "permission_target": "*",
}
```

Take schemas and read/write types from upstream public definitions. `inline_definitions()` resolves supported local `$defs` before schema composition. The core supplies and checks its local `world_version` and evidence on writes, then strips that version before calling `execute`; native resource concurrency checks remain the adapter's responsibility.

`requires_permission=False` applies only to tools delegated by the recorded synthetic benchmark protocol. Preserve native business consent and execution gates. For additional scoped grants or exact confirmations, implement the corresponding native transport and use the core's existing permission/approval checks.

## Two execution patterns

- **Direct execution:** the host calls `run_ready`; environment methods execute native calls synchronously. PM-Bench is the existing example.
- **Runner-owned execution:** run the core in a worker and use `ExecutionChannel.call("tool", name=..., arguments=...)`. Translate the queued action into a native request. Match its receipt with `accept(id, result=..., error=...)`. τ² is the existing example. There is one outstanding call; stale or duplicate receipts are rejected. Close the channel before joining an interrupted worker and reconcile unknown effects before any retry.

Incoming data must contain public dialogue, delivered notifications, obtained tool results, and public policy only. Keep scenario objects, labels, private preferences, evaluator state, and future schedules outside core context. Simulator and judge receive their own permitted inputs.

## Required adapter acceptance

1. A public message reaches the actual core prompt with actor/time/source provenance.
2. A native read returns evidence; a native write executes once with its actual receipt.
3. Tool errors, duplicate IDs, waiting, termination, and budget exhaustion produce inspectable outcomes.
4. Fresh tasks isolate state; persistent sessions and branches follow the benchmark specification.
5. Raw model traffic, internal calls, memory changes, native traces, and scores are retained with hashes.

Start from `tests/test_runtime_core.py`, `tests/test_benchmark_bridges.py`, and the existing adapters. Supplied-decision tests verify mechanics. Actual model runs measure agent behavior. `prospective_control.agent.make_client(model, key_file, response_hook)` selects the backend from the model ID. OpenAI IDs use Responses with strict JSON and low reasoning effort, and need `--key-file`. Bedrock Claude IDs (containing `anthropic.`, or a `arn:aws:bedrock:` ARN) use `prospective_control.bedrock.BedrockClient`, which calls Converse with native structured output (`outputConfig.textFormat` json_schema), falls back to one non-strict tool (tool choice `auto`) when Bedrock rejects a schema as too large for its grammar, and sends reasoning effort as `outputConfig.effort`. Credentials and region come from the standard AWS chain (plus `AWS_REGION`, which the pinned botocore does not read itself), with no repository configuration and no key file. See the README's Bedrock section. Model seeds are currently unsupported and recorded as unsent.
