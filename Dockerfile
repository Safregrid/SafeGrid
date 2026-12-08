# SafeGrid single-origin production image (see docs/DEPLOY.md).
#
# Build context is the repo root:
#   docker build -t safegrid .
#
# Stage 1 builds the PWA, stage 2 is the Python 3.11 runtime serving
# both the API and the built frontend from one origin. SQLite lives on
# SAFEGRID_DB_PATH (/data/...) so it can sit on a persistent volume.

# --- Stage 1: frontend ---------------------------------------------------
FROM node:20-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Empty means the same-origin default ("/api") in src/api/client.js.
# Only set this for a split-origin deployment, e.g.
#   --build-arg VITE_API_BASE_URL=https://api.example.org/api
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

# --- Stage 2: runtime -----------------------------------------------------
FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    SAFEGRID_DB_PATH=/data/safegrid.db
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/app ./app
COPY --from=frontend-build /build/frontend/dist /app/frontend/dist
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health', timeout=4)" || exit 1
# Exactly one worker: the grid scheduler runs in the app lifespan, so a
# second worker would fetch and score everything twice (and both would
# contend for the single SQLite writer).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
