# ST-02: image hub. Konteks build adalah akar repo.
FROM ghcr.io/astral-sh/uv:0.11.7 AS uv

FROM python:3.12-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY shared/pyproject.toml shared/
COPY hub/pyproject.toml hub/
COPY node/pyproject.toml node/
RUN uv sync --frozen --no-dev --package classgate-hub --no-install-workspace
COPY shared shared
COPY hub hub
RUN uv sync --frozen --no-dev --package classgate-hub \
 && useradd --system --uid 10001 --home-dir /nonexistent classgate \
 && install -d -o classgate -g classgate -m 0700 /data/uploads
ENV PATH=/app/.venv/bin:$PATH
USER classgate
WORKDIR /app/hub
EXPOSE 8000
# Satu proses: penjadwal dan dispatcher berjalan di dalam hub.
CMD ["uvicorn", "classgate_hub.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header"]
