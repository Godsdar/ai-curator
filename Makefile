.PHONY: env env-prod up deploy demo down logs backup restore eval approve check check-backend \
	check-frontend check-config

# Create .env with random passwords
env:
	@python3 scripts/make-env.py

# Create .env for a server: make env-prod DOMAIN=school.example
env-prod:
	@python3 scripts/make-env.py "$(DOMAIN)"

# Build and start
up:
	@docker compose up --build --wait || { echo; echo "Last lines of the migration log:"; \
		docker compose logs --no-log-prefix --tail 5 migrate; exit 1; }

# The same on a server, but never with unsafe settings
deploy:
	@python3 scripts/check-prod.py
	@docker compose build
	@# The application checks its settings itself. Here the old version still works.
	@docker compose run --rm --no-deps worker python -c "from app.core.config import *; Settings(); IntegrationSettings()"
	@$(MAKE) --no-print-directory up

# Copy the database and the files to BACKUP_DIR
backup:
	docker compose run --rm backup once

# Replace the database and the files with a copy: make restore FROM=2026-12-29T03-00-00Z
restore:
	@test -n "$(FROM)" || { echo "Which copy? make restore FROM=..."; docker compose run --rm backup list; exit 1; }
	@docker compose stop api worker scheduler bot
	@docker compose run --rm backup restore "$(FROM)" || { docker compose start api worker scheduler bot; exit 1; }
	@docker compose up --detach --wait

# Create demo users and the demo course
demo:
	docker compose run --rm demo

# Stop, data is kept
down:
	docker compose down

logs:
	docker compose logs --follow api worker scheduler bot migrate

# Ask the reference set and write backend/evals/RESULTS.md. Needs Docker and Ollama.
# An interrupted run continues. MODEL=name measures one model, AGAIN=1 asks everything anew
# into a new file, NOTE="text" goes to the report.
eval:
	@cd backend && \
	APP_ANTHROPIC_API_KEY="$${ANTHROPIC_API_KEY:-$$(sed -n 's/^ANTHROPIC_API_KEY=//p' ../.env 2>/dev/null)}" \
	uv run python -m evals.run $(if $(MODEL),--model "$(MODEL)") $(if $(AGAIN),--again) $(if $(NOTE),--note "$(NOTE)")

# Take over the ticks and notes from backend/evals/REVIEW.md, or create the file
approve:
	@cd backend && uv run python -m evals.review

# Linters, types, tests and build. CI also starts the stack and looks for secrets.
check: check-backend check-frontend

# Configuration files. CI runs this too.
check-config:
	sh scripts/check-config.sh

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q

check-frontend:
	cd frontend && bun run typecheck && bun test && bun run build
