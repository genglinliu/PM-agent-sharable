# Benchmark Development Guide

Start with [the evaluation playbook](evaluation.md), then read [the core API](core.md) and your assigned specification:

| Assignment | Entry point | Status |
| --- | --- | --- |
| [Gaia2](gaia2.md) | RQ1: native scenario builder, clock, notifications | Ready for implementation |
| [HALO-Arena](halo.md) | RQ2: checkpoint adapter and response evaluation | Ready for implementation |
| [MemPABench](mempabench.md) | RQ3: personal-agent facade, IX, persistent state, probes | Ready for implementation |
| [τ²-bench](tau2.md) | RQ1: existing native adapter and launcher | Working smoke evaluation; expand the evaluation |
| [PM-Bench](pmbench.md) | RQ1: existing native adapter and launcher | Working full development week |

Each specification identifies source versions, files to change, input/output boundaries, validation, and deliverables. These files and [the reference index](references.md) are sufficient to start from this standalone folder. Upstream dependencies and benchmark datasets are downloaded from their recorded public sources.

## Shared development rules

- Keep general decision, memory, task, monitoring, and revision logic in `src/prospective_control/`; place native protocol translation in `adapters/<benchmark>/`.
- Use the same `CoreAgent` for each benchmark. Bind the benchmark's public tools and native environment directly.
- Add dependency/version manifests under `environments/` and a single launch command under `experiments/RQ1/`, `RQ2/`, or `RQ3/`.
- Keep all documentation and comments in English. Write concrete instructions and observed results directly.
- Record development changes before freezing an evaluation batch. Preserve every scored run, failure, and interruption with exact source/input versions.

The core has working fresh-episode execution and checkpoint recording. Restoring a core into a new process/branch and enforcing a model-visible history cutoff are explicit MemPABench deliverables. Some core implementation helpers currently live in `human_workspace/`; standalone imports use their environment-independent code.

See [current evidence](evidence.md) for run scope, [references](references.md) for pinned upstream sources, and [package validation](validation.md) for independent setup/check results. The package contains implementation and fixtures; recorded model trajectories remain in the originating experiment archive.
