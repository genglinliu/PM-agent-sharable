#!/bin/sh
# Prepare one isolated environment and invoke the selected native benchmark.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
BENCHMARK=${1:?Usage: run_core_benchmark.sh pmbench|tau2 [arguments]}
shift
case "$BENCHMARK" in
    pmbench) SCRIPT=experiments/RQ1/run_pmbench_core.py ;;
    tau2) SCRIPT=experiments/RQ1/run_tau2.py ;;
    *) echo "Unknown benchmark: $BENCHMARK" >&2; exit 2 ;;
esac
if [ ! -x .venv-rq1/bin/python ]; then
    uv venv --python 3.11 .venv-rq1
fi
if ! .venv-rq1/bin/python -c 'import jsonschema,tiktoken' 2>/dev/null; then
    uv pip install --python .venv-rq1/bin/python -r environments/rq1_core_requirements.lock.txt
fi
if [ "$BENCHMARK" = tau2 ]; then
    python3 experiments/RQ1/prepare_core_benchmarks.py
    if ! .venv-rq1/bin/python -c 'import importlib.util; assert importlib.util.find_spec("tau2")'; then
        uv pip install --python .venv-rq1/bin/python -r environments/rq1_core_requirements.lock.txt
        uv pip install --python .venv-rq1/bin/python --no-deps .cache/benchmarks/tau2_v020
    fi
fi
exec .venv-rq1/bin/python "$SCRIPT" "$@"
