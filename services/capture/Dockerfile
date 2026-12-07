# A menos que isso que algum serviço precise, mude apenas os caminhos relativos ao serviço

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=services/capture/pyproject.toml,target=services/capture/pyproject.toml \
    --mount=type=bind,source=libs/python/common/pyproject.toml,target=libs/python/common/pyproject.toml \
    uv sync --frozen --no-dev --no-install-workspace --package capture-service

COPY pyproject.toml uv.lock ./
COPY libs/python/common libs/python/common
COPY services/capture services/capture
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package capture-service

# Base comum da API e do worker
FROM python:3.12-slim AS app

RUN useradd --system --uid 1001 --no-create-home app
WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app services/capture/alembic.ini ./alembic.ini
COPY --chown=app:app services/capture/migrations ./migrations

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# capture-worker (#30): com o Chromium headless do Playwright, num estágio à parte para a
# imagem da API não carregar o navegador. `docker build --target worker`. O `playwright
# install` usa a versão do pacote do venv, então navegador e biblioteca sempre combinam
FROM app AS worker

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# libatomic1: o node que vem no pacote do Playwright precisa dela para rodar o instalador
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/* \
    && chmod -R a+rX /ms-playwright
USER app

CMD ["arq", "capture_service.worker.WorkerSettings"]

# A API: último estágio, o padrão do `docker build` sem --target
FROM app AS api

USER app
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/live')"

CMD ["uvicorn", "capture_service.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
