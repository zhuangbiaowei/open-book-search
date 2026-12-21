.PHONY: dev-up dev-down migrate api worker web test lint typecheck eval index-rebuild sync probe e2e dedupe

PY := uv run --no-sync

dev-up:
	./scripts/dev-up.sh

dev-down:
	docker compose -f deploy/docker-compose.yml down

migrate:
	$(PY) obs db upgrade head

api:
	$(PY) obs serve --host 0.0.0.0 --port 8000

worker:
	$(PY) arq obs_api.worker.WorkerSettings

sync:
	$(PY) obs sync --max-batches 5

probe:
	$(PY) obs probe --limit 200

index-rebuild:
	$(PY) obs index rebuild

dedupe:
	$(PY) obs works dedupe --dry-run

sources:
	$(PY) obs sources list

test:
	$(PY) pytest tests/unit tests/adapters

test-integration:
	OBS_TEST_DATABASE_URL=postgresql+psycopg://obs:obs@localhost:5432/obs_test $(PY) pytest tests/integration -m integration

test-all: test test-integration

lint:
	$(PY) ruff check .

typecheck:
	$(PY) mypy packages apps/api

e2e:
	./scripts/run-e2e.sh

eval:
	$(PY) python -m obs_eval --api http://localhost:8000 --queries packages/eval/queries/seed.jsonl
