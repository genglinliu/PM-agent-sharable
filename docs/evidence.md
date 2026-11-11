# Current Implementation and Evidence

As of November 10, 2026. The standalone core shares AgentControl with the Web agent and runs without ARE installed. It includes progressive Markdown memory, time/event tasks, monitoring, revision, source validation, and resource accounting. Fresh-episode execution is implemented. Cross-process/branch restoration remains an explicit integration task.

| Benchmark | Configuration and scope | Result |
| --- | --- | --- |
| τ² v0.2.0 | Retail, airline, telecom: first task each, two trials each; agent and user `gpt-6-luna`; 80 native steps, 10 errors, 200 core calls/episode; environment seeds 42/43 | 5/6 native successes: retail 1/2, airline 2/2, telecom 2/2 |
| PM-Bench v9 | Full fixed development week, 80 scenes; `gpt-6-luna`; 1,200 core-call limit; one charged public clock query per scene plus agent queries | Set-F1 61.7%, precision 78.8%, recall 50.6% |

Both used the same frozen shared core. The API backend used Responses with low reasoning effort; model seeds were unsupported and unsent. Final batches used 252 requests/responses, 2,049,357 input tokens, and 40,032 output tokens. Provider price was unavailable. All nine development runs, including failures and interruption, were retained in the originating repository's verified experiment archives.

The τ² result covers a smoke selection; the PM-Bench result covers one known development week. Gaia2, HALO-Arena, and MemPABench adapters have specifications in this package and await implementation. Public benchmark code/data inspected during development are developer-visible.

This shareable package carries code, fixtures, source manifests, and this summary. New collaborators generate their own complete artifacts with the bundled launchers. `SOURCE_MANIFEST.json` records the delivered bytes and source provenance; it also identifies export-only presentation changes. See [package validation](validation.md) for isolated setup/check results.
