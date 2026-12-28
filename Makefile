.PHONY: env up demo down logs check check-backend check-frontend

# Создать .env со случайными паролями
env:
	@python3 scripts/make-env.py

# Собрать и запустить
up:
	docker compose up --build --wait

# Создать демопользователей
demo:
	docker compose run demo

# Остановить, данные сохраняются
down:
	docker compose down

logs:
	docker compose logs --follow api

# Те же проверки, что в CI
check: check-backend check-frontend

check-backend:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q

check-frontend:
	cd frontend && bun run typecheck && bun test && bun run build
