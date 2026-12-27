FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_HTTP_TIMEOUT=600 ORT_DISABLE_TELEMETRY=1
WORKDIR /app
RUN pip install --no-cache-dir uv==0.11.19
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/app ./backend/app
COPY --from=web /web/dist ./frontend/dist
RUN useradd --system scribe && chown scribe /app
USER scribe
ENV APP_ENV=production
CMD ["sh", "-c", "exec .venv/bin/uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-8000} --timeout-graceful-shutdown 25 --proxy-headers --forwarded-allow-ips='*'"]
