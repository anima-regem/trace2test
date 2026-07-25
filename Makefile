SHELL := /bin/bash
FOUNDRY := $(HOME)/.local/bin/foundryctl

.PHONY: bootstrap up down sync services services-down seed provision golden test lint demo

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
	uv run python -m scripts.seed_demo

provision: ## Create SigNoz account, webhook channel, alert rule, dashboard
	uv run python -m scripts.provision_signoz

golden: ## End-to-end golden path: failure -> alert -> incident -> case -> reproduce -> verify
	uv run python -m scripts.golden_path

test:
	uv run pytest -q

lint:
	uv run ruff check .

demo: services seed ## Everything a fresh demo needs after `make bootstrap`
