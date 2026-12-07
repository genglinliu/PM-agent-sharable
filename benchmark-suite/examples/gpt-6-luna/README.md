# GPT-6 Luna reference rollouts

These are the ten scored examples collected on December 7, 2026, Pacific time. Every acting CoreAgent used `gpt-6-luna` through OpenAI Responses. Each row represents one native benchmark unit. Some units include required preceding sessions or a native comparison arm. The examples use developer-visible training tasks. The score shows the recorded native outcome, including valid zero scores.

## Browse the examples

| RQ | Benchmark | Native unit | Recorded metrics | Evidence |
| --- | --- | --- | --- | --- |
| RQ1 | PM-Bench | d1_s1 | Set F1 1 | [Score](../../outputs/RQ1/pmbench_core/core_2026_12_07_00_18_46/trajectory.score.md) · [Run config](../../outputs/RQ1/pmbench_core/core_2026_12_07_00_18_46/config.json) · [Trace manifest](../../archive/outputs/RQ1/pmbench_core/core_2026_12_07_00_18_46.manifest.json) · [Archive](../../archive/outputs/RQ1/pmbench_core/core_2026_12_07_00_18_46.tar.gz) |
| RQ1 | τ²-bench | retail/1 | Reward 1 | [Score](../../outputs/RQ1/tau2_core/core_2026_12_07_00_18_53/scores.json) · [Run config](../../outputs/RQ1/tau2_core/core_2026_12_07_00_18_53/config.json) · [Trace manifest](../../archive/outputs/RQ1/tau2_core/core_2026_12_07_00_18_53.manifest.json) · [Archive](../../archive/outputs/RQ1/tau2_core/core_2026_12_07_00_18_53.tar.gz) |
| RQ1 | Gaia2 | scenario_universe_24_lr8en2 | Success rate 0 | [Score](../../outputs/RQ1/gaia2_core/core_2026_12_07_00_18_58/scores.json) · [Run config](../../outputs/RQ1/gaia2_core/core_2026_12_07_00_18_58/config.json) · [Trace manifest](../../archive/outputs/RQ1/gaia2_core/core_2026_12_07_00_18_58.manifest.json) · [Archive](../../archive/outputs/RQ1/gaia2_core/core_2026_12_07_00_18_58.tar.gz) |
| RQ2 | HALO | `social_and_cultural_life_01/blockage_2` at checkpoint 0 | Automatic acceptability 0 | [Score](../../outputs/RQ2/halo_core/core_2026_12_07_00_19_22/scores.json) · [Run config](../../outputs/RQ2/halo_core/core_2026_12_07_00_19_22/config.json) · [Trace manifest](../../archive/outputs/RQ2/halo_core/core_2026_12_07_00_19_22.manifest.json) · [Archive](../../archive/outputs/RQ2/halo_core/core_2026_12_07_00_19_22.tar.gz) |
| RQ2 | ProActEval | membership_family_boundary_03 | Anticipation precision 1, Anticipation recall 0.875, Total coverage 1 | [Score](../../outputs/RQ2/proact_core/core_2026_12_07_00_19_41/scores.json) · [Run config](../../outputs/RQ2/proact_core/core_2026_12_07_00_19_41/config.json) · [Trace manifest](../../archive/outputs/RQ2/proact_core/core_2026_12_07_00_19_41.manifest.json) · [Archive](../../archive/outputs/RQ2/proact_core/core_2026_12_07_00_19_41.tar.gz) |
| RQ2 | π-Bench | researcher_task_012 | COMP 0, PROC 0.5 | [Score](../../outputs/RQ2/pibench_core/core_2026_12_07_00_19_46/scores.json) · [Run config](../../outputs/RQ2/pibench_core/core_2026_12_07_00_19_46/config.json) · [Trace manifest](../../archive/outputs/RQ2/pibench_core/core_2026_12_07_00_19_46.manifest.json) · [Archive](../../archive/outputs/RQ2/pibench_core/core_2026_12_07_00_19_46.tar.gz) |
| RQ3 | MemPABench | user_a/pre_01 with its native setup | IX exact match 1, Text-face score 5 | [Score](../../outputs/RQ3/mempabench_core/core_2026_12_07_00_25_36/scores.json) · [Run config](../../outputs/RQ3/mempabench_core/core_2026_12_07_00_25_36/config.json) · [Trace manifest](../../archive/outputs/RQ3/mempabench_core/core_2026_12_07_00_25_36.manifest.json) · [Archive](../../archive/outputs/RQ3/mempabench_core/core_2026_12_07_00_25_36.tar.gz) |
| RQ3 | DC-Bench | basic_format_table, native control and treatment | control judge score 0, prospective_control_core judge score 1 | [Score](../../outputs/RQ3/dcbench_core/core_2026_12_07_00_21_26/scores.json) · [Run config](../../outputs/RQ3/dcbench_core/core_2026_12_07_00_21_26/config.json) · [Trace manifest](../../archive/outputs/RQ3/dcbench_core/core_2026_12_07_00_21_26.manifest.json) · [Archive](../../archive/outputs/RQ3/dcbench_core/core_2026_12_07_00_21_26.tar.gz) |
| RQ3 | VitaBench 2.0 | A891207/sub_A891207_1 | User reward 0 | [Score](../../outputs/RQ3/vitabench_core/core_2026_12_07_00_22_00/scores.json) · [Run config](../../outputs/RQ3/vitabench_core/core_2026_12_07_00_22_00/config.json) · [Trace manifest](../../archive/outputs/RQ3/vitabench_core/core_2026_12_07_00_22_00.manifest.json) · [Archive](../../archive/outputs/RQ3/vitabench_core/core_2026_12_07_00_22_00.tar.gz) |
| RQ3 | JARVIS-Bench | z8a2 questionnaire item 92 | core_replay survey accuracy 1 | [Score](../../outputs/RQ3/jarvisbench/matched_pilot_2026_12_07_00_22_17/scores.json) · [Run config](../../outputs/RQ3/jarvisbench/matched_pilot_2026_12_07_00_22_17/config.json) · [Trace manifest](../../archive/outputs/RQ3/jarvisbench/matched_pilot_2026_12_07_00_22_17.manifest.json) · [Archive](../../archive/outputs/RQ3/jarvisbench/matched_pilot_2026_12_07_00_22_17.tar.gz) |

The [machine-readable index](index.json) records the original task arguments, campaign and source fingerprints, archive SHA-256, and the paths of the original audit files. Each trace manifest lists every archived file. The raw traffic is preserved in the gzip archives. Some archived logs include paths from the original host. Use the local commands below for restoration.

## Open the raw rollouts

Fetch the Git LFS trace archives from the repository root. To inspect the frozen code and other replay inputs as well, fetch `benchmark-suite/archive/code/**` with Git LFS. The trace archives alone are sufficient to restore the recorded audit files.

```bash
git lfs pull --include="benchmark-suite/archive/outputs/**"
cd benchmark-suite
python3 experiments/RQ2/manage_artifacts.py restore \
  --manifest archive/outputs/RQ1/tau2_core/core_2026_12_07_00_18_53.manifest.json \
  --destination /tmp/pm-agent-rollout-review
```

Replace the example manifest with the manifest from any row. The destination will contain the original `outputs/` tree for that run. Start with the model and tool events in `audit.jsonl` or the native audit files listed in the index. See the [collection handoff](../../docs/trajectory_collection/README.md) for setup, the Claude backend changes, and coverage reporting.
