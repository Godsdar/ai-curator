.PHONY: env up demo down logs check check-backend check-frontend

# Create .env with random passwords
env:
	@python3 scripts/make-env.py

# Build and start
up:
	docker compose up --build --wait

# Create demo users
demo:
	docker compose run demo

# Stop, data is kept
down:
	docker compose down

logs:
	docker compose logs --follow api

# The same linters, types, tests and build as in CI
check: check-backend check-frontend

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q

check-frontend:
	cd frontend && bun run typecheck && bun test && bun run build
