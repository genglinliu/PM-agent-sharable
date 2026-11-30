#!/usr/bin/env bash
# Launcher for VibeLifeBench native OpenClaw runs on raven.
# Patch 3 (upstream issue #2): run_eval.py writes `think = ...` into agents.kwargs,
# but the pinned Terrarium (7d641ea) OpenClawAgent has no `think` parameter.
# We let run_eval.py write the config (--dry-run), drop that line, then run Terrarium.
# Usage: run_vlb.sh <run_eval.py args, e.g. --model openrouter/z-ai/glm-5.2 --tasks X>
set -euo pipefail
source /local/gzkang/env.sh
cd /local/gzkang/VibeLifeBench
cfg=$(python3 scripts/run_eval.py "$@" --dry-run | awk "/^config/{print \$2}")
sed -i "/^think = /d" "$cfg"
echo "config: $cfg"
.venv/bin/terrarium run -c "$cfg"
python3 scripts/run_eval.py --report "${cfg%.toml}"
