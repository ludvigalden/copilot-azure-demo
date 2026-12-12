# One image serves the SPA and the API: the SPA is built first and copied
# into the API image as its static files.

FROM node:24-alpine AS spa
WORKDIR /src/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
RUN npm run build

FROM python:3.13-slim AS api
RUN pip install --no-cache-dir uv==0.9.18
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src/services/api
# The locked dependencies first, so a source change reuses their layer.
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY services/api/ ./
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=api /app/.venv /app/.venv
COPY --from=spa /src/apps/web/dist /app/wwwroot
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    STATIC_DIR=/app/wwwroot \
    PORT=8080
USER app
EXPOSE 8080
ENTRYPOINT ["itsupport-api"]
