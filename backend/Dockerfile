FROM ghcr.io/astral-sh/uv:0.11-python3.13-trixie-slim AS build
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Dependencies get their own layer, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

FROM python:3.13-slim-trixie
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# A new volume takes the owner of the folder it is mounted over.
RUN useradd --system --no-create-home app && install -d -o app /data/materials
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY app app
USER app
# The port is not published, only Nginx can reach it. That is why the
# X-Forwarded-For header can be trusted here: Nginx writes it itself.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", \
     # Less than the 10 seconds Docker waits before it kills the process.
     "--timeout-graceful-shutdown", "7"]
