# Collaborator development guide

Read [the core contract](core.md), [the nine-benchmark execution guide](evaluation.md), and your benchmark specification. This repository is self-contained: preparation downloads pinned upstream sources and public data; each launcher runs the included shared core.

| RQ | Priority 1 | Priority 2 | Priority 3 |
| --- | --- | --- | --- |
| RQ1: reliable fulfillment | [PM-Bench](pmbench.md) | [τ²](tau2.md) | [Gaia2](gaia2.md) |
| RQ2: latent needs and joint intentions | [HALO](halo.md) | [ProActEval](proact.md) | [π-Bench](pibench.md) |
| RQ3: personal calibration | [MemPABench](mempabench.md) | [DC-Bench](dcbench.md) | [VitaBench](vitabench.md) |

Existing adapters have native API validation. Start by reproducing a small scored run with your own key, review the public transcript and grader inputs, then expand coverage. Fix adapter mechanics without adding task-specific solving rules. Keep failures, source/input versions, prompts and real receipts. See [validation](validation.md) and [evidence](evidence.md).
