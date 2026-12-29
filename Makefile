CORE_PYTHON ?= $(if $(wildcard .venv-core/bin/python),.venv-core/bin/python,python3)
WEB_PYTHON ?= .venv-are-poc/bin/python
.PHONY: setup setup-core setup-web web web-replay web-mobile test test-web
setup: setup-core
setup-core:
	test -x .venv-core/bin/python || uv venv --python 3.11 .venv-core
	uv pip install --python .venv-core/bin/python -r environments/core_requirements.lock.txt
	uv pip install --python .venv-core/bin/python --no-deps -e .
setup-web:
	test -x .venv-are-poc/bin/python || uv venv --python 3.11 .venv-are-poc
	uv pip install --python .venv-are-poc/bin/python -r environments/are_personal_world/requirements.lock.txt
web:
	bash experiments/RQ2/mobile_workspace.sh --local-only $(ARGS)
web-replay:
	bash experiments/RQ2/mobile_workspace.sh --local-only --finance-config environments/finance/replay_portfolio.json $(ARGS)
web-mobile:
	bash experiments/RQ2/mobile_workspace.sh $(ARGS)
test:
	PYTHONPATH=src:. $(CORE_PYTHON) -m unittest tests.test_runtime_core tests.test_benchmark_bridges tests.test_response_phases tests.test_pibench_adapter tests.test_mempabench_store tests.test_vibelifebench_adapter tests.test_bedrock_client -v
test-web:
	PYTHONPATH=src:. $(WEB_PYTHON) -m unittest discover -s tests -v

.PHONY: training-gym
training-gym:
	$(WEB_PYTHON) experiments/RQ2/run_training_gym.py $(ARGS)

.PHONY: training-gym-one
training-gym-one:
	$(MAKE) -C benchmark-suite training-gym-one ARGS='$(ARGS)'
