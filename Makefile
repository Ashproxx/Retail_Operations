PYTHON ?= python

.PHONY: platform-install platform-lint platform-test platform-migrate platform-check platform-up platform-down
platform-install:
	$(PYTHON) -m pip install -r requirements-dev.txt

platform-lint:
	$(PYTHON) -m ruff check
	$(PYTHON) -m ruff format --check

platform-test:
	$(PYTHON) -m pytest tests/platform tests/foundation -q

platform-migrate:
	$(PYTHON) -m app.db upgrade

platform-check:
	$(PYTHON) -m app.db check

platform-up:
	docker compose -f compose.multi-agent.yml up --build -d

platform-down:
	docker compose -f compose.multi-agent.yml down
