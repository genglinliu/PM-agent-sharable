#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
# Compatibility alias: finance is included in the default app and workspace root.
exec bash "$repo/experiments/RQ2/mobile_workspace.sh" --local-only "$@"
