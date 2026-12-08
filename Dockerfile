# =============================================================================
# Ma-yi Sentinel — convenience wrapper for building from the REPO ROOT.
#
# This file must stay in lockstep with backend/Dockerfile (same stages, same
# ENV defaults) — the only difference is that COPY sources are prefixed with
# backend/ because the build context here is the repo root, not backend/.
# If you change one, change the other. If you don't need repo-root builds,
# prefer building from backend/ directly and delete this file:
#   cd backend && docker compose up --build
#
# Build from repo root:
#   docker build -f Dockerfile -t mayi-sentinel:latest .
# =============================================================================

# ---------- Stage 1: build React frontend ----------
FROM node:22-slim AS frontend
WORKDIR /fe

COPY backend/frontend/package.json backend/frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund 2>/dev/null || npm install --no-audit --no-fund

COPY backend/frontend/ ./
# Empty VITE_API_URL → browser uses same origin (FastAPI serves SPA + /api)
ENV VITE_API_URL=
RUN npm run build

# ---------- Stage 2: install Python dependencies ----------
FROM python:3.11-slim AS builder
WORKDIR /build

COPY backend/requirements-frozen.txt backend/requirements.txt ./
RUN pip install --prefix=/install --no-cache-dir -r requirements-frozen.txt \
    || pip install --prefix=/install --no-cache-dir -r requirements.txt

# ---------- Stage 3: lean runtime image ----------
FROM python:3.11-slim
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

# Application source (backend context)
COPY backend/ ./

# Overlay production SPA build
COPY --from=frontend /fe/dist /app/frontend/dist

# Build arg for Phase 7 forecast model (CPU torch + chronos). Default off keeps image lean.
ARG WITH_FORECAST=false

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000 \
    ROLE=all \
    WORKER_HEAVY=false \
    WITH_FORECAST=${WITH_FORECAST} \
    DATA_SOURCE=yfinance \
    PAIRS=EURUSD=X,GBPUSD=X,^STOXX50E,^DJI \
    TIMEFRAMES=1h,4h \
    RUNNER_MODE=replay \
    AUTO_SCAN_ENABLED=true \
    AUTO_SCAN_INTERVAL_SEC=900 \
    AUTO_SCAN_MODE=replay \
    AUTO_SCAN_TIMEFRAME=1h \
    AUTO_SCAN_PERIOD=5d \
    MONITOR_INTERVAL_SEC=1800 \
    EXECUTE_ENABLED=false \
    ML_MIN_SAMPLES=8 \
    ML_MIN_NEW_LABELS=2 \
    ML_OVERFIT_GAP=0.22 \
    ML_BOOTSTRAP_MAX_RATIO=1.0 \
    ML_BOOTSTRAP_FLOOR=40 \
    ML_AUTO_RETRAIN=true \
    EXEC_KILL_SWITCH=false \
    ALERT_TICK_SEC=15 \
    ALERT_ARM_ATR=0.75 \
    ALERT_REARM_ATR=1.0 \
    ALERT_ENTER_CHASE_ATR=0.25 \
    ALERT_FEED_MAX_AGE_SEC=120 \
    ALERT_COOLDOWN_SEC=300 \
    OMP_NUM_THREADS=1

RUN mkdir -p delivery/logs execution/logs data/store backtest/reports frontend/dist data/seed \
    && chmod +x start.sh start-react.sh start-stage2.sh start-worker.sh docker-entrypoint.sh 2>/dev/null || true

# Bake seed candle CSVs into the image so the entrypoint can copy them into
# an empty bind-mounted data/store on first boot (immediate /api/candles).
COPY backend/data/store/ data/seed/

# Do NOT switch to a non-root USER here. Compose bind-mounts
# (delivery/logs, data/store, …) often land as root-owned on the host; a
# non-root process could not write signals/logs and the desk went empty on
# every container restart. The entrypoint chmod's the mounts at start.
ENV AUTO_SCAN_ON_START=true

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=25s --retries=3 \
    CMD curl -f "http://127.0.0.1:${PORT}/api/health" || exit 1

ENTRYPOINT ["bash", "docker-entrypoint.sh"]
CMD ["bash", "start-react.sh"]
