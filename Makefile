SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

COMPOSE := docker compose
ENV_LOAD := set -a; [ -f .env ] && source .env; set +a
PYTHON := $(shell [ -x backend/.venv/bin/python ] && echo backend/.venv/bin/python || echo python3)

.PHONY: help up dev-up down logs psql migrate reset-db samples seed smoke-test llm-check test test-backend test-frontend test-integration eval

help: ## Show available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

up: ## Start core services (postgres, redis, migrate, api, worker, frontend)
	$(COMPOSE) up -d --build
	$(COMPOSE) ps

dev-up: ## Start core services plus dev inspection tools (Adminer, Flower, RedisInsight)
	$(COMPOSE) --profile dev up -d --build
	$(COMPOSE) --profile dev ps

down: ## Stop and remove all containers (including dev profile)
	$(COMPOSE) --profile dev down

logs: ## Tail logs across all running services
	$(COMPOSE) --profile dev logs -f --tail=100

psql: ## Open an interactive psql shell against the PostgreSQL container
	@$(ENV_LOAD); \
	$(COMPOSE) exec postgres psql -U "$${POSTGRES_USER:-docintel}" -d "$${POSTGRES_DB:-docintel}"

migrate: ## Apply Alembic migrations (alembic upgrade head) via the one-shot migrate service
	$(COMPOSE) run --rm migrate

reset-db: ## Drop and recreate the public schema, re-enable extensions, apply migrations, and bootstrap admin
	@$(ENV_LOAD); \
	$(COMPOSE) exec -T postgres psql -U "$${POSTGRES_USER:-docintel}" -d "$${POSTGRES_DB:-docintel}" \
		-c "DROP SCHEMA public CASCADE; CREATE SCHEMA public; CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pgcrypto;"; \
	$(COMPOSE) run --rm migrate; \
	$(COMPOSE) exec -T api python -c "from app.core.config import get_settings; from app.db.session import create_db_engine, create_session_factory; from app.security.bootstrap import bootstrap_admin; s = get_settings(); bootstrap_admin(create_session_factory(create_db_engine(s)), s)"

samples: ## Generate the 15 showcase sample files under samples/ (plus manifest.json)
	$(PYTHON) scripts/generate_samples.py

seed: ## Upload all /samples documents to the running API (pass WAIT=1 to await completion)
	@if [ ! -f samples/manifest.json ]; then $(PYTHON) scripts/generate_samples.py; fi
	@if [ -x backend/.venv/bin/python ]; then \
		backend/.venv/bin/python scripts/seed.py $(if $(WAIT),--wait,); \
	elif python3 -c "import httpx" >/dev/null 2>&1; then \
		python3 scripts/seed.py $(if $(WAIT),--wait,); \
	else \
		$(COMPOSE) exec -T -e DOCINTEL_API_URL=http://127.0.0.1:8000 api python /scripts/seed.py --samples /samples $(if $(WAIT),--wait,); \
	fi

llm-check: ## Verify GEMINI_API_KEY, available models, and one real structured JSON call inside api container
	$(COMPOSE) exec -T api python -m app.llm.check

smoke-test: ## Run end-to-end readiness checks, upload /samples via API, and print PASS/FAIL table
	@if [ ! -f samples/manifest.json ]; then $(PYTHON) scripts/generate_samples.py; fi
	@bash scripts/smoke_test.sh

test-backend: ## Run backend unit tests (+ integration tests if TEST_DATABASE_URL is exported), ruff, mypy
	@if [ -x backend/.venv/bin/pytest ]; then \
		cd backend && .venv/bin/pytest && .venv/bin/ruff check app tests alembic && .venv/bin/mypy app; \
	else \
		cd backend && pytest; \
	fi

test-integration: ## Run DB integration tests against TEST_DATABASE_URL from .env (Postgres must be running)
	@$(ENV_LOAD); \
	if [ -z "$${TEST_DATABASE_URL:-}" ]; then echo "TEST_DATABASE_URL is not set (see .env.example)" >&2; exit 1; fi; \
	cd backend && TEST_DATABASE_URL="$$TEST_DATABASE_URL" .venv/bin/pytest -m integration

test-frontend: ## Run frontend TypeScript typecheck, Vitest suite, and Vite build
	cd frontend && npm run typecheck && npm test && npm run build

test: test-backend test-frontend ## Run both backend and frontend test suites

eval: ## Run end-to-end evaluation against the running API (pass SKIP_LARGE=1 to skip the 1000-page PDF)
	@if [ ! -f samples/synthetic/ground_truth.json ]; then $(PYTHON) evaluation/generate_corpus.py; fi
	$(PYTHON) evaluation/run_eval.py $(if $(SKIP_LARGE),--skip-large,)

eval-dataset: ## Generate the 150-doc Faker+ReportLab benchmark dataset and 1000-page stress PDF
	$(PYTHON) evaluation/generate_dataset.py

eval-run: ## Run full-pipeline evaluation over evaluation/dataset -> results.json + EVALUATION_REPORT.md
	@if [ ! -f evaluation/dataset/ground_truth.json ]; then $(PYTHON) evaluation/generate_dataset.py; fi
	$(PYTHON) evaluation/run_evaluation.py --concurrency $${EVAL_CONCURRENCY:-2} --min-interval $${EVAL_MIN_INTERVAL:-2.5}
