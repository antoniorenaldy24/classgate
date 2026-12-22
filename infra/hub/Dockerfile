# ST-02: image hub. Konteks build adalah akar repo.
FROM ghcr.io/astral-sh/uv:0.11.7 AS uv

# Bootstrap disajikan hub sendiri supaya layar tetap rapi saat internet sekolah mati.
FROM python:3.12-slim-bookworm AS aset
RUN python - <<'PY'
import base64, hashlib, os, urllib.request
url = "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css"
data = urllib.request.urlopen(url, timeout=60).read()
expected = "QWTKZyjpPEjISv5WaRU9OFeRpok6YctnYmDr5pNlyT2bRjXh0JMhjY6hW+ALEwIH"
assert base64.b64encode(hashlib.sha384(data).digest()).decode() == expected, "berkas berubah"
os.makedirs("/aset/vendor")
open("/aset/vendor/bootstrap.min.css", "wb").write(data)
PY

FROM python:3.12-slim-bookworm
# Pango dan huruf untuk ekspor PDF (WeasyPrint).
RUN apt-get update -q \
 && apt-get install -qy --no-install-recommends \
      fonts-dejavu-core libharfbuzz-subset0 libpango-1.0-0 libpangoft2-1.0-0 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1 XDG_CACHE_HOME=/tmp
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY shared/pyproject.toml shared/
COPY hub/pyproject.toml hub/
COPY node/pyproject.toml node/
RUN uv sync --frozen --no-dev --package classgate-hub --no-install-workspace
COPY shared shared
COPY hub hub
COPY --from=aset /aset/ hub/static/
RUN uv sync --frozen --no-dev --package classgate-hub \
 && useradd --system --uid 10001 --home-dir /nonexistent classgate \
 && install -d -o classgate -g classgate -m 0700 /data/uploads
ENV PATH=/app/.venv/bin:$PATH
USER classgate
WORKDIR /app/hub
EXPOSE 8000
# Satu proses: penjadwal dan dispatcher berjalan di dalam hub.
CMD ["uvicorn", "classgate_hub.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header"]
