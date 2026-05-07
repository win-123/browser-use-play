PYTHON ?= python3

.PHONY: install install-dev validate test parse run

install:
	$(PYTHON) -m pip install -e .
	$(PYTHON) -m playwright install chromium

install-dev:
	$(PYTHON) -m pip install -e ".[dev]"
	$(PYTHON) -m playwright install chromium

validate:
	$(PYTHON) scripts/validate_config.py

test:
	$(PYTHON) -m pytest -q

parse:
	bash scripts/run.sh --parse "$(CMD)"

run:
	bash scripts/run.sh "$(CMD)"
