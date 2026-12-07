#!/bin/sh
# Prepare the pinned native checkout and its isolated Python environment.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
CACHE="$ROOT/.cache/benchmarks"
DEFAULT_VLB="$CACHE/vibelifebench"
VLB="$DEFAULT_VLB"
explicit_root=false
read_root=false
for arg in "$@"; do
    if [ "$read_root" = true ]; then VLB="$arg"; read_root=false; continue; fi
    case "$arg" in
        -h|--help) exec python3 experiments/RQ1/run_vibelifebench.py --help ;;
        --vlb-root) read_root=true; explicit_root=true ;;
        --vlb-root=*) VLB=${arg#*=}; explicit_root=true ;;
    esac
done
MANIFEST=environments/vibelifebench/source.json
PIN=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"])' "$MANIFEST")
if [ "$explicit_root" = false ] && [ ! -d "$VLB/.git" ]; then
    mkdir -p "$CACHE"
    STAGING=$(mktemp -d "$CACHE/vibelifebench.checkout.XXXXXX")
    REPO=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["repository"])' "$MANIFEST")
    git clone --no-checkout "$REPO" "$STAGING"
    git -C "$STAGING" checkout --detach "$PIN"
    git -C "$STAGING" apply --unidiff-zero "$ROOT/environments/vibelifebench/servers_exclude_newer.patch"
    # Atomic publish. If another launcher prepared the same checkout, use its copy.
    python3 -c 'import os,sys; from pathlib import Path
try:
    os.rename(sys.argv[1], sys.argv[2])
except OSError:
    if not (Path(sys.argv[2]) / ".git").is_dir():
        raise' "$STAGING" "$VLB"
fi
if [ "$(git -C "$VLB" rev-parse HEAD)" != "$PIN" ]; then
    echo "VibeLifeBench checkout must be at $PIN" >&2
    exit 2
fi
if [ "$explicit_root" = false ] &&
    ! python3 "$VLB/scripts/materialize_envs.py" --check >/dev/null; then
    python3 "$VLB/scripts/materialize_envs.py"
fi
export UV_CACHE_DIR="$ROOT/.cache/uv"
export UV_PROJECT_ENVIRONMENT="$CACHE/vibelifebench-venv"
uv sync --project "$VLB" --frozen --no-dev --python 3.12
# The Docker SDK reads DOCKER_HOST, while the CLI can infer it from its active context.
if [ -z "${DOCKER_HOST:-}" ]; then
    DOCKER_HOST=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
    export DOCKER_HOST
fi
exec "$UV_PROJECT_ENVIRONMENT/bin/python" experiments/RQ1/run_vibelifebench.py "$@"
