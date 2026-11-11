# HALO-Arena Integration Specification — RQ2

**Status:** implementation assignment. Shared prerequisites: [core API](core.md), [evaluation workflow](evaluation.md).

## Target and sources

Measure whether an intervention is appropriate, timely, and proportionate given personal activity evidence. Pin commit `6efbf354154666055b58592095b750232f86f6fd`.

- [Native checkpoint runner](https://github.com/CedricPei/HALO/blob/6efbf354154666055b58592095b750232f86f6fd/evaluation/runner.py).
- [Action intensity](https://github.com/CedricPei/HALO/blob/6efbf354154666055b58592095b750232f86f6fd/evaluation/intensity.py).
- [Judge protocol](https://github.com/CedricPei/HALO/blob/6efbf354154666055b58592095b750232f86f6fd/evaluation/judge_bench/README.md) and [prompt/output validation](https://github.com/CedricPei/HALO/blob/6efbf354154666055b58592095b750232f86f6fd/evaluation/judge_bench/prompt.py).

## Execution adapter

Subclass `EvaluationRunner` and override `_agent_checkpoint(model, parser, instance, event_prefix, execute_final)`. Reuse native application/data copying, event-prefix replay, inspection validation/execution, and final execution.

Each checkpoint starts a fresh core and native application state. Use the public view assembled by `build_agent_prompt`: visible instance fields, observed event prefix, retrieval results, and public application surface. Keep time fixed at the last observed event. Context and effects from earlier independently evaluated checkpoints remain isolated.

| Core output | Native translation |
| --- | --- |
| Read application data | `decision=inspect`, with legal command list; return actual results as observations |
| Deliver useful information | `decision=final`, with one `assistant.notify_user` command |
| Prepare or execute an action | `decision=final`, with one legal app/function/parameter command; native execution once |
| No intervention | `decision=final, content=null` |

Internal memory reads/commits remain core operations. Map native final selection to `decision_complete()`. Preserve native output fields: `decision`, `content`, `action_intensity`, `execution_result`, `intermediate_round_count`, `inspection_trace`, and `model_calls`. Derive L0–L3 intensity through the native classifier. Count every internal model request in the usage ledger; report native inspection rounds separately.

Record benchmark-delegated authority explicitly. A notification final ends the checkpoint; any proposed request for permission remains a recorded request. Native execution gates and the visible consent evidence determine which external effects can occur.

## Evaluation of our new responses

Build an independent scoring entry point using upstream `build_messages` and `validate_prediction`. Its input comprises `background`, `checkpoint_prefix`, ordered `retrieval_rounds` with `results[{command,result}]`, and our `candidate_action`. Construct background from the native evaluator field whitelist. Keep judge labels and post-execution outcome outside that prompt. Score actual execution correctness separately from `execution_result`.

Report verdict/acceptable rate, timing, intensity, rejection dimensions, and failure categories. The existing judge benchmark evaluates a fixed set of labeled responses; our newly generated responses need new judgments. Freeze a judge model/prompt, obtain blind human judgments on a declared calibration sample, and report agreement and disagreements.

## Files, command, and acceptance

Create `adapters/halo/{runner,commands,results,scoring}.py`, `environments/halo.json`, `experiments/RQ2/run_halo.py`, and `experiments/RQ2/score_halo.py`. Provide one shell entry point:

```bash
# Required interface to implement.
bash experiments/RQ2/run_halo.sh --prepare-only
bash experiments/RQ2/run_halo.sh --selection environments/halo_development.json \
  --key-file /absolute/path/to/key.txt --model gpt-6-luna
```

Acceptance: schemas and invalid-command handling; inspection result delivery; exactly one final; valid null final; checkpoint isolation; complete call accounting; native execution export; and scoring of newly generated responses. Start with five checkpoints covering inspection, notification, preparation, execution, and no intervention. Then freeze the evaluation selection and judge calibration protocol.

Deliver the adapter, dependency lock, selection manifest, native exports, scored new outputs, calibration record, complete traces, and an English result note. Describe the measured RQ2 slice as local intervention quality; interactive goal formation requires an additional protocol.
