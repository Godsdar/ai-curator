.PHONY: env up demo down logs check check-backend check-frontend

# Create .env with random passwords
env:
	@python3 scripts/make-env.py

# Build and start
up:
	@docker compose up --build --wait || { echo; echo "Last lines of the migration log:"; \
		docker compose logs --no-log-prefix --tail 5 migrate; exit 1; }

# Create demo users and the demo course
demo:
	docker compose run --rm demo

# Stop, data is kept
down:
	docker compose down

logs:
	docker compose logs --follow api worker scheduler bot migrate

# Linters, types, tests and build. CI also starts the stack and looks for secrets.
check: check-backend check-frontend

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q

check-frontend:
	cd frontend && bun run typecheck && bun test && bun run build
