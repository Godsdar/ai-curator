.PHONY: env up demo down logs eval approve check check-backend check-frontend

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

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q

check-frontend:
	cd frontend && bun run typecheck && bun test && bun run build
