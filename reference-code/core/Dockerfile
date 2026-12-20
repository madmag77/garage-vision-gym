# gymcore: core's API/WebSocket server with the dashboard build. Build context: the repository root
#   docker build -f core/Dockerfile -t gymcore:m3 .     (deploy/compose.yaml does this)
# Debian, not Alpine: Rollup's native parser fails on musl ("Code is nested too deeply" on svelte's sources).
FROM node:24-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
# Only the sources: a node_modules or dist of the build machine must never overwrite the ones built here.
COPY dashboard/index.html dashboard/vite.config.ts dashboard/svelte.config.js dashboard/tsconfig.json ./
COPY dashboard/src ./src
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
# uv is mounted for each `uv sync` only: the image does not keep it (nothing runs it at run time). astral/uv is the
# Docker Hub mirror of ghcr.io/astral-sh/uv, as in vision/Dockerfile
WORKDIR /app
COPY core/pyproject.toml core/uv.lock core/.python-version ./
RUN --mount=from=astral/uv:0.11.6,source=/uv,target=/usr/local/bin/uv uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python3
COPY core/src ./src
RUN --mount=from=astral/uv:0.11.6,source=/uv,target=/usr/local/bin/uv uv sync --frozen --no-dev --python /usr/local/bin/python3
# The exercise catalogue is vision's file (one source of truth); the dashboard is built above.
COPY vision/src/gymvision/exercises.yaml /app/share/exercises.yaml
COPY --from=dashboard /dashboard/dist /app/share/dashboard
ENV PATH=/app/.venv/bin:$PATH GYM_EXERCISES_FILE=/app/share/exercises.yaml GYM_DASHBOARD_DIR=/app/share/dashboard
# Not root, also under a plain docker run: compose sets GYM_UID:GYM_GID (the box user, 1000:1000 there). Nothing in
# /app needs writing at run time (bytecode is compiled at build time).
USER 1000:1000
EXPOSE 8090
ENTRYPOINT ["gymcore"]
CMD ["serve", "--migrate"]
