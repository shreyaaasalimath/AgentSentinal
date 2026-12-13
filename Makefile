# AgentSentinel developer workflow. Requires: docker (compose), uv, go>=1.24, node>=22 + pnpm.
SHELL := /bin/bash
PY := .venv/bin/python
export AS_ENV ?= development

.PHONY: setup infra migrate dev stop seed demo test test-unit test-integration test-security test-rego test-go \
        lint evaluate benchmark verify web gateway clean

setup:            ## Install Python deps, start Postgres+OPA, migrate
	uv sync --all-extras
	$(MAKE) infra migrate

infra:
	docker compose up -d postgres opa
	@for i in $$(seq 1 60); do docker compose exec -T postgres pg_isready -U agentsentinel >/dev/null 2>&1 && break; sleep 1; done

migrate:
	.venv/bin/alembic upgrade head

dev: infra        ## Start providers (8090), API (8000), worker, and gateway (8080) if built
	scripts/dev-restart.sh
	@if [ -x services/gateway/bin/gateway ]; then scripts/gateway-restart.sh; fi

stop:
	-@for s in api worker providers gateway web; do [ -f .run/$$s.pid ] && kill $$(cat .run/$$s.pid) 2>/dev/null; rm -f .run/$$s.pid; done

seed:             ## Deterministic synthetic data for providers + AgentSentinel (resets both)
	$(PY) -m agentsentinel_connectors.sandbox.seed
	$(PY) -m agentsentinel_api.seed

demo-data:        ## Populate the console with a realistic mix of synthetic activity (resets data)
	$(PY) -m scripts.demo_data

demo:             ## Run the narrated scenario demos A-M against the running stack
	$(PY) -m scripts.demo

test: test-unit test-rego test-integration

test-unit:
	.venv/bin/pytest tests/unit -q

test-integration:
	.venv/bin/pytest tests/integration -q

test-security:
	.venv/bin/pytest tests/security -q
	.venv/bin/bandit -q -r packages services apps -x '*/tests/*,*/node_modules/*' -ll
	.venv/bin/pip-audit --progress-spinner off --skip-editable

test-rego:
	docker run --rm -v $$PWD/packages/policy/rego:/rego:ro openpolicyagent/opa:1.23.0 test /rego -v | tail -3

test-go:
	cd services/gateway && go test ./...

lint:
	.venv/bin/ruff check .

evaluate:         ## Benchmark lab: baselines A/B vs AgentSentinel over the scenario corpus
	$(PY) -m agentsentinel_eval.run --out reports/evaluation

benchmark:        ## Load test through the gateway; writes reports/benchmarks
	$(PY) -m agentsentinel_eval.load --out reports/benchmarks

verify: lint test-unit test-rego test-integration test-security  ## Everything CI runs

clean: stop
	docker compose down -v
