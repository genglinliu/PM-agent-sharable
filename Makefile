PYTHON ?= $(if $(wildcard .venv-are-poc/bin/python),.venv-are-poc/bin/python,python3)
.PHONY: setup web web-replay web-mobile test
setup:
	uv venv --python 3.11 .venv-are-poc
	uv pip install --python .venv-are-poc/bin/python -r environments/are_personal_world/requirements.lock.txt
web:
	bash experiments/RQ2/finance_workspace.sh $(ARGS)
web-replay:
	bash experiments/RQ2/human_workspace.sh --port 8770 --finance-config environments/finance/replay_portfolio.json $(ARGS)
web-mobile:
	bash experiments/RQ2/mobile_workspace.sh --finance-config environments/finance/live_portfolio.json $(ARGS)
test:
	PYTHONPATH=src:. $(PYTHON) -m unittest discover -s tests -v
