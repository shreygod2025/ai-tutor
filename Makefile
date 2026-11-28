.PHONY: bootstrap hooks-install up down web start agent typecheck test verify verify-docs format format-check verify-tcy-handoff verify-openapi verify-delivery verify-tutor-core db-migrate lessons-prewarm lessons-rollback-plans lessons-prepare-demos verify-lesson-plan-lane verify-lesson-journey

PYTHON ?= python
NPM ?= npm
COMPOSE ?= docker compose

# Prefer the project venv when it exists, so `make test` never depends on whatever
# python is first on PATH (a system/conda base can carry a broken pytest).
VENV_WIN := workers/agent/.venv/Scripts/python.exe
VENV_NIX := workers/agent/.venv/bin/python
PY := $(if $(wildcard $(VENV_WIN)),$(VENV_WIN),$(if $(wildcard $(VENV_NIX)),$(VENV_NIX),$(PYTHON)))

bootstrap:
	$(NPM) install
	$(PYTHON) -m venv workers/agent/.venv
	$(PY) -m pip install -e "./workers/agent[dev]"

hooks-install:
	$(PYTHON) scripts/install_hooks.py

up:
	$(COMPOSE) up -d
	@echo "LiveKit ws://127.0.0.1:7880  Redis :6379  Postgres :5432  MinIO :9000"
	@echo "Observability is opt-in: docker compose --profile observability up -d"

down:
	$(COMPOSE) down

web:
	$(NPM) run dev -w web

# Production: the migrations, then the built web app on every address (`::`) and $PORT.
start:
	$(NPM) start

agent:
	$(NPM) run agent

typecheck:
	$(NPM) run typecheck -w @tutor/contracts
	$(NPM) run typecheck -w web
	$(PY) scripts/checks.py ruff

test:
	$(NPM) run test -w @tutor/contracts
	$(NPM) run test -w web
	$(PY) scripts/checks.py pytest
	$(MAKE) verify

verify:
	$(PY) scripts/checks.py verify

# Docs-mode forbidden scan: fails if a rejected orchestrator re-enters a live
# document. Separate target because it covers docs the code scan skips.
verify-docs:
	$(PY) scripts/checks.py verify-docs

# ---------------------------------------------------------------------------
# Parity with package.json. Every npm script has a make target that runs the same
# command (up, down and hooks-install are make-only). Adding a script to
# package.json means adding its target here too.
# ---------------------------------------------------------------------------
verify-tcy-handoff:
	$(NPM) run verify:tcy-handoff

# The HTTP routes in apps/web/app/api and docs/integration/openapi.yaml name the same operations.
verify-openapi:
	$(PY) scripts/verify-openapi.py

verify-delivery:
	$(NPM) run verify:delivery

verify-tutor-core:
	$(NPM) run verify:tutor-core

db-migrate:
	$(NPM) run db:migrate

# Plans again every topic whose plan has an earlier shape than the worker teaches, or is
# degraded, and with --compiler one another compiler made, once, right after such an upgrade
# (docs/operations/runbooks/prewarm-lessons.md). Its flags go in ARGS:
# make lessons-prewarm ARGS="--dry-run", make lessons-prewarm ARGS="--compiler --dry-run"
lessons-prewarm:
	$(NPM) run lessons:prewarm -- $(ARGS)

# Before rolling back to a release that teaches an earlier plan shape: makes each version's
# plan of that shape current again (docs/operations/runbooks/release-lesson-plans.md).
# A dry run unless ARGS has --apply:
# make lessons-rollback-plans ARGS="--to-schema <shape> --to-compiler <version>"
lessons-rollback-plans:
	$(NPM) run lessons:rollback-plans -- $(ARGS)

# Prepares every demo lesson of the catalogue (LIMITS.paths.demoCatalogue) that is not
# ready, so each starts at once from the home page (deploy/railway/README.md). Each one
# started is a paid compile. Its flags go in ARGS: make lessons-prepare-demos ARGS="--dry-run"
lessons-prepare-demos:
	$(NPM) run lessons:prepare-demos -- $(ARGS)

verify-lesson-plan-lane:
	$(NPM) run verify:lesson-plan-lane

verify-lesson-journey:
	$(NPM) run verify:lesson-journey

format:
	$(NPM) run format

format-check:
	$(NPM) run format:check
