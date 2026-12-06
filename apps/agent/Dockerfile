FROM node:24-bookworm-slim AS dashboard
WORKDIR /build
COPY package.json package-lock.json ./
COPY apps/dashboard/package.json ./apps/dashboard/package.json
RUN npm ci
COPY apps/dashboard/ ./apps/dashboard/
COPY tooling/typescript/ ./tooling/typescript/
RUN npm run build --workspace @cadence/dashboard

FROM python:3.12-slim-bookworm AS application
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    VOICE_DATABASE_PATH=/data/cadence.sqlite3 \
    VOICE_BUSINESS_PATH=/app/data/business.json
RUN apt-get update && apt-get install -y --no-install-recommends libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY apps/agent/pyproject.toml ./apps/agent/pyproject.toml
RUN pip install --no-cache-dir uv==0.13.9 \
    && uv sync --locked --no-dev --no-install-workspace
COPY apps/agent /app/apps/agent
COPY data /app/data
COPY tools /app/tools
COPY --from=dashboard /build/apps/dashboard/dist /app/apps/dashboard/dist
RUN uv sync --locked --no-dev \
    && useradd --uid 10001 --create-home cadence \
    && mkdir -p /data && chown cadence:cadence /data
USER cadence
ENV PATH=/app/.venv/bin:$PATH
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=6s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready',timeout=5)"
CMD ["uvicorn", "voice_agent.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--ws-max-size", "32768", "--ws-max-queue", "16"]
