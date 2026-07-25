SHELL := /bin/bash
FOUNDRY := $(HOME)/.local/bin/foundryctl

.PHONY: bootstrap up down sync services services-down seed provision golden test lint ui demo

bootstrap: sync up provision ## One-time setup: deps + SigNoz + provisioning

sync:
	uv sync --all-extras

up: ## Cast SigNoz + MCP via Foundry
	$(FOUNDRY) cast -f casting.yaml --format text

down:
	cd pours/deployment && docker-compose down

services: ## Start demo services + control plane + simulator (host processes)
	./scripts/dev_up.sh

services-down:
	./scripts/dev_down.sh

seed: ## Fire the demo request that produces the semantic failure
	uv run python scripts/seed_demo.py

provision: ## Create SigNoz account, webhook channel, alert rule, dashboard
	uv run python scripts/provision_signoz.py

golden: ## End-to-end golden path check
	./scripts/verify_golden_path.sh

test:
	uv run pytest -q

lint:
	uv run ruff check .

ui:
	cd ui && npm install && npm run build

demo: services seed ## Everything a fresh demo needs after `make bootstrap`
