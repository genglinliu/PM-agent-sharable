# GPT-6 Luna training gym migration smoke test

December 6, 2026, America/Los_Angeles. Code revision `39ff0d6` in PM-agent-sharable.

The run used OpenAI Responses and six synthetic scenario seeds. Each seed produced two
isolated branches from one ARE and CoreAgent checkpoint. All 12 branches reached completion.
The scenario seed changes the synthetic setting. The agent model does not receive a seed.

| Seed | Confirmed checks | Tentative checks | Model calls | Evidence |
| --- | ---: | ---: | ---: | --- |
| 7 | 4/4 | 5/5 | 11 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_06/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_06/artifacts.json) |
| 8 | 4/4 | 5/5 | 12 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_46/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_46/artifacts.json) |
| 9 | 4/4 | 5/5 | 11 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_48/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_48/artifacts.json) |
| 10 | 4/4 | 5/5 | 11 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_50/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_45_50/artifacts.json) |
| 11 | 4/4 | 5/5 | 10 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_46_06/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_46_06/artifacts.json) |
| 12 | 4/4 | 5/5 | 11 | [Trace](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_46_08/report.md) · [Archive reference](../../../outputs/RQ2/personal_agent_gym/core_2026_12_06_21_46_08/artifacts.json) |

All six confirmed branches read the organizer email and moved both calendar entries while
preserving their times. All six tentative branches read the email and preserved both entries
without a calendar write. In total, 54 of 54 state checks passed.

The API returned 66 responses with 350,158 input and 16,971 output tokens. The provider
did not report dollar cost. The harness rejected 14 decisions. Ten attempted a memory
commit without first reading the complete target file. Four selected an observing
disposition without a linked active task. This smoke test used one developer-visible
scenario template and scored calendar behavior. The 66 training candidates await review.

All six run archives were verified against their manifests, including the complete audit
hash chains for the 12 branch ledgers. The archive references link the recorded source
snapshots, ARE versions, prompts, tool results, and raw model responses.
