SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE_FILE := infra/docker-compose.yml
ENV_FILE := .env
COMPOSE := docker compose --env-file $(ENV_FILE) -f $(COMPOSE_FILE)

# Same UID/GID for api, worker and tusd, so the shared storage dir stays writable.
export AGRIDRONE_UID := $(shell id -u)
export AGRIDRONE_GID := $(shell id -g)

.PHONY: help env dirs build up down logs ps test lint fmt migrate seed mock-data public-data samples-data seed-fixture openapi openapi-check gate-a0

help: ## Show available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

env: ## Create .env and add any missing keys from .env.example
	uv run python scripts/sync_env.py

dirs: ## Create the data/storage directories with the host user
	mkdir -p data/store/_uploads data/synthetic data/public data/samples data/work

build: env ## Rebuild the api/worker image (needed after dependency changes)
	$(COMPOSE) build api worker

up: env dirs ## Build and start the local stack, then wait for healthchecks
	$(COMPOSE) up -d --build --wait --wait-timeout 420

down: env ## Stop the local stack
	$(COMPOSE) down --remove-orphans

logs: env ## Follow service logs
	$(COMPOSE) logs -f --tail=100

ps: env ## Show service status
	$(COMPOSE) ps

test: ## Run the test suite
	uv run --group geo --group cv pytest

lint: ## Run ruff and mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt: ## Format and auto-fix code
	uv run ruff format .
	uv run ruff check --fix .

migrate: ## Apply database migrations
	uv run alembic upgrade head

seed: ## Seed the demo organization, farm, parcels and flights
	uv run agridrone db seed

PRESET ?= water
SEED ?= 42
DATASET ?= odm_brighton_beach

mock-data: ## Generate mock data (step 02, Part A)
	uv run --group geo --group cv agridrone mock generate --preset $(PRESET) --seed $(SEED) --overwrite

public-data: ## Download a public dataset (step 02, Part B)
	uv run agridrone mock download --dataset $(DATASET)

samples-data: ## Download free-licence sample photos/videos (step 02, Part C)
	uv run agridrone mock samples

seed-fixture: ## Build the demo seed fixture (DB insert in step 03)
	uv run agridrone mock seed-db

openapi: ## Write openapi/openapi.json
	uv run agridrone openapi --out openapi/openapi.json

openapi-check: ## Fail if openapi/openapi.json is stale
	uv run agridrone openapi --check --out openapi/openapi.json

gate-a0: lint test openapi-check ## A0 gate (includes the compose smoke test)
	bash tests/smoke/cli_help.sh
	bash tests/smoke/compose_up.sh
