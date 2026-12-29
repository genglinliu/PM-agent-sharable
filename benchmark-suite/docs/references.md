# References and Protocol Versions

Source review date: November 10, 2026. The RQs are: **RQ1 reliable fulfillment**, including coordination and revision propagation; **RQ2 latent needs and jointly formed intentions**; **RQ3 personal calibration through feedback**. Benchmark-to-RQ mapping is our evaluation design.

## Integration targets

| Benchmark | Pinned source | Local specification |
| --- | --- | --- |
| PM-Bench v9 | [e1093c470c8981daf522d4ef047a7c3a71e077d7](https://github.com/genglinliu/PMBench/tree/e1093c470c8981daf522d4ef047a7c3a71e077d7) | [PM-Bench](pmbench.md) |
| τ² v0.2.0 | [f8de30c298689cbe0117d76a378e7315a17e5bd8](https://github.com/sierra-research/tau2-bench/tree/f8de30c298689cbe0117d76a378e7315a17e5bd8) | [τ²](tau2.md) |
| Gaia2 / ARE | [a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4](https://github.com/facebookresearch/meta-agents-research-environments/tree/a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4) | [Gaia2](gaia2.md) |
| HALO-Arena | [6efbf354154666055b58592095b750232f86f6fd](https://github.com/CedricPei/HALO/tree/6efbf354154666055b58592095b750232f86f6fd) | [HALO](halo.md) |
| MemPABench | [45dea874cc5cf9dad4bec5646cd2456eaab5bc3a](https://github.com/mempabench/mempabench/tree/45dea874cc5cf9dad4bec5646cd2456eaab5bc3a) | [MemPABench](mempabench.md) |

`BENCHMARK_SOURCES.json` records targeted upstream file URLs and SHA-256 hashes from the source review. Re-fetch these exact revisions when implementing; record downloaded datasets/dependencies and any patches separately. Licenses and attribution remain governed by each upstream distribution.

## Additional reviewed benchmarks

- RQ1: [AppWorld](https://github.com/StonyBrookNLP/appworld), [ToolSandbox](https://github.com/apple-aiml-research/ToolSandbox).
- RQ2: [ProActEval](https://github.com/AgentACE-AI/ProAct), [π-Bench](https://github.com/Simplified-Reasoning/Pi-Bench).
- RQ3: [DC-Bench](https://github.com/NimaVahdat/decision-context-benchmark), [VitaBench 2.0](https://github.com/meituan-longcat/VitaBench-2.0), [PAST-Bench](https://github.com/Gen-Verse/PAST-Bench).

The [evaluation playbook](evaluation.md) lists their priorities and capability coverage. iPrefBench and the two similarly named Jarvis benchmarks remain follow-up candidates pending complete public access/evaluation availability. Implementations in this package cover τ² and PM-Bench; the remaining targets have explicit implementation assignments.
