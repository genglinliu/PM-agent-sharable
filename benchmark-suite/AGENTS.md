# Collaborator Agent Instructions

This folder is the complete working repository. Start with `README.md`,
`docs/README.md`, `docs/core.md`, and the assigned benchmark specification.
The source/version references and evaluation design are included locally.

- RQ1: reliable fulfillment, coordination and revision propagation.
- RQ2: latent needs and jointly formed intentions.
- RQ3: personal calibration through feedback.
- Keep general policy in `src/prospective_control/`; native messages, tools,
  clock/event integration and simulator state belong in `adapters/<benchmark>/`.
  ARE is the Gaia2/Web sandbox; the core runs independently of ARE.
- Reuse CoreAgent observe/run_ready, session boundaries, restore/resume and
  read-only memory. Preserve checkpoint and history-cutoff contracts.
- Never branch solving policy on task/scenario IDs or expose evaluator labels,
  future events, private preferences or scenario provenance to the tested agent.
  Keep simulator and judge inputs isolated from agent memory.
- Use synthetic tools only within the benchmark's recorded delegation/consent.
- Preserve existing files and raw evidence. Archive superseded material with a
  path/reason manifest. Keep upstream files unchanged or record exact patches.
- Add inputs in `data/`, pinned manifests/locks in `environments/`, launchers in
  `experiments/RQ1`, `RQ2`, or `RQ3`, and tests in `tests/`.
- Provide a single launch command and a zero-model `--prepare-only` path. Keep
  benchmark dependencies in their own environment and preserve the minimal core.
- Use `outputs/RQ<n>/<benchmark>/<run>_YYYY_MM_DD_HH_MM_SS/`, with timestamps from
  `zoneinfo.ZoneInfo('America/Los_Angeles')`. Save config, models, seeds (including
  unsupported seeds), prompts, source/data versions, exact requests/responses,
  tools, memory changes, scores, usage/cost and completion/failure status.
- Record actor, time, sources and causal links for decisions, feedback, memory
  and tool effects. Retain failures/interruption and verified replay archives.
- Freeze implementation before comparisons; identify developer-visible tasks
  and document any subsequent changes driven by evaluation feedback.
- Keep credentials, virtual environments, personal Web state and ordinary local
  checks ignored. Keep actual benchmark evidence and its dependencies trackable.
- Write docs and comments in English, state concrete behavior directly, and
  distinguish implementation, plans and measured results.
- Run `make test` for core changes, native adapter tests in the matching runtime,
  and `make test-web` when changing the Web host. No paid reruns for doc/layout
  changes. Update README and the corresponding spec with validated commands.
