#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
environment="$repo/.venv-are-poc"
if [[ ! -x "$environment/bin/python" ]]; then
  uv --cache-dir "$repo/.venv-are-poc-cache" venv --python 3.11 "$environment"
  uv --cache-dir "$repo/.venv-are-poc-cache" pip install --python "$environment/bin/python" -r "$repo/environments/are_personal_world/requirements.lock.txt"
fi
exec "$environment/bin/python" "$repo/experiments/RQ2/run_mobile_workspace.py" "$@"
