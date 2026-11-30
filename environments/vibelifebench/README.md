# VibeLifeBench environment pin and patches

Native OpenClaw baseline runs on raven (`/local/gzkang/VibeLifeBench`).

## Pins
- VibeLifeBench: `e55744876a4928fa36772f64952bbe3581ed16ca` (main, 2026-11-04)
- Terrarium: `7d641ea587687e7360f2bf74951b9353c2894b18` (from upstream `uv.lock`, unchanged)
- OpenClaw: `2026.7.1` (paper version), npm deps resolved `--before=2026-07-31T10:22:54Z`
- Mock-service Python deps resolved `--exclude-newer 2026-07-31T10:22:54Z`
  (resolved mcp 1.29.0, fastmcp 3.4.5)
- Model: OpenRouter `z-ai/glm-5.2`, `reasoning_effort=xhigh`; `models.json` is generated
  from `~/keys/openrouter.txt` on the server and is not tracked.

## Patches (all three work around open upstream issues)
1. `servers_exclude_newer.patch` — all 22 `servers/*_mock/Dockerfile`: replace
   `pip install .` with a date-bounded `uv pip install`. Without it the images get
   mcp 2.x and every service fails at import (upstream issue #3).
2. `openclaw.Dockerfile` — builds `terrarium/openclaw:latest` with OpenClaw 2026.7.1
   instead of upstream `openclaw@latest` (upstream issue #3).
3. `run_vlb.sh` — runs `run_eval.py --dry-run`, deletes the `think = ...` line the
   pinned Terrarium cannot accept, then runs Terrarium (upstream issue #2).
   Consequence: OpenClaw's own think level is left at its default; the model-side
   `reasoning_effort=xhigh` from `models.json` still applies.

## Known upstream limitations not patched (affect baseline and validity)
- The task `PROMPT` in each `task.py` is not passed to OpenClaw, and the agent sees
  container wall-clock time instead of the benchmark's virtual time (issue #2).
- `galapagos_no_us_transit` is infeasible under the constraints shown to the agent;
  its rubric silently relaxes the single-ticket requirement (issue #2 comment).

## Runs (eval_set, 20 tasks, 1 attempt)
- Smoke: `galapagos_no_us_transit`, job `openrouter_z-ai_glm-5.2_1tasks_20261125_133047`,
  score 0.20 (8/41 checks), 236 LLM calls, 442 tool calls, context 45.2M
  (89.8% cache read), output 149k, est. $8.91 at OpenRouter list price.
- Remaining 19 tasks: job `openrouter_z-ai_glm-5.2_19tasks_20261125_141125`, tmux
  `vlb_glm52_19`, `--concurrent 4` (in progress).
