.PHONY: up down install test api migrate reindex demo

up:
	docker compose up -d

down:
	docker compose down

install:
	pip install -e ".[dev]"

migrate:
	alembic upgrade head

test:
	pytest -q

api:
	uvicorn forge.api.main:app --reload --host 0.0.0.0 --port 8000

demo:
	forge demo reset
