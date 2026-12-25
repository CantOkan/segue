# Segue in one container: the API, the worker and the interface. Start it with
# docker-compose.yml, which also decides who can reach it.

FROM --platform=$BUILDPLATFORM node:22-slim AS interface
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --compile-bytecode
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/segue ./segue
COPY --from=interface /frontend/dist ./interface
# The user below may read all of it and change nothing, whatever the modes were outside.
RUN python -m compileall -q segue migrations \
    && rm pyproject.toml uv.lock \
    && chmod -R u=rwX,go=rX .

FROM python:3.13-slim
# A new volume takes over the owner and the mode of the folder it is mounted on.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin segue \
    && install -d -m 700 -o segue -g segue /data
COPY --from=app /app /app
WORKDIR /app
# Without SEGUE_HOST Segue listens inside the container only, so nobody opens it to a network by
# accident. docker-compose.yml sets it, together with a port for this computer alone.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SEGUE_DATA_DIR=/data \
    SEGUE_INTERFACE_DIR=/app/interface
USER segue
EXPOSE 8321
HEALTHCHECK --interval=1m --timeout=5s --start-period=30s CMD ["python", "-c", "\
import http.client; \
segue = http.client.HTTPConnection('127.0.0.1', 8321, timeout=4); \
segue.request('GET', '/api/health'); \
raise SystemExit(segue.getresponse().status != 200)"]
CMD ["python", "-m", "segue"]
