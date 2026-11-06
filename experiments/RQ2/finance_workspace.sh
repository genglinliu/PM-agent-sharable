#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
exec bash "$repo/experiments/RQ2/mobile_workspace.sh" --local-only --port 8770 --workspace-root "$repo/data/human_workspaces/finance" --finance-config "$repo/environments/finance/live_portfolio.json" "$@"
