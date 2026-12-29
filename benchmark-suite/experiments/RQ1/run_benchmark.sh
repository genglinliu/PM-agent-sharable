#!/bin/sh
# One-command native preparation, isolated dependencies, shared-core evaluation.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
BENCHMARK=${1:?Usage: run_benchmark.sh pmbench|tau2|gaia2|halo|proact|pibench|mempabench|dcbench|vitabench|vibelifebench|jarvisbench [arguments]}
shift
export UV_CACHE_DIR="$ROOT/.cache/uv"
case "$BENCHMARK" in
 vibelifebench) exec sh environments/vibelifebench/run.sh "$@" ;;
 pmbench|tau2) exec sh experiments/RQ1/run_core_benchmark.sh "$BENCHMARK" "$@" ;;
 gaia2) ENV=.venv-gaia2; PY=3.11; LOCK=gaia; SCRIPT=experiments/RQ1/run_gaia2.py ;;
 vitabench) ENV=.venv-vita; PY=3.12; LOCK=vita; SCRIPT=experiments/RQ3/run_vitabench.py ;;
 halo|proact|pibench) ENV=.venv-native-benchmarks; PY=3.12; LOCK=native; SCRIPT=experiments/RQ2/run_${BENCHMARK}.py ;;
 mempabench|dcbench|jarvisbench) ENV=.venv-native-benchmarks; PY=3.12; LOCK=native; SCRIPT=experiments/RQ3/run_${BENCHMARK}.py ;;
 *) echo "Unknown benchmark: $BENCHMARK" >&2; exit 2 ;;
esac
python3 experiments/RQ1/prepare_nine_benchmarks.py "$BENCHMARK"
if [ ! -x "$ENV/bin/python" ]; then uv venv --python "$PY" "$ENV"; fi
if [ ! -f "$ENV/.nine-benchmarks-$LOCK" ] || ! cmp -s "environments/benchmarks/${LOCK}_requirements.lock.txt" "$ENV/.nine-benchmarks-$LOCK"; then
 uv pip sync --python "$ENV/bin/python" "environments/benchmarks/${LOCK}_requirements.lock.txt"
 case "$BENCHMARK" in
  gaia2) uv pip install --python "$ENV/bin/python" --no-deps .cache/benchmarks/nine/gaia2 ;;
  vitabench) uv pip install --python "$ENV/bin/python" --no-deps -e .cache/benchmarks/nine/vitabench ;;
 esac
 cp "environments/benchmarks/${LOCK}_requirements.lock.txt" "$ENV/.nine-benchmarks-$LOCK"
fi
exec "$ENV/bin/python" "$SCRIPT" "$@"
