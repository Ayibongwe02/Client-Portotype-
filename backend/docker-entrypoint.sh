#!/usr/bin/env bash
# Ma-yi Sentinel container entrypoint.
# Seeds candle CSVs when the bind-mounted store is empty, ensures log dirs
# are writable even when the compose volumes land as root-owned, then starts
# the app. Runs as root so bind mounts are always writable; the previous
# USER mayi image could not write delivery/logs or data/store after restart
# and silently dropped signals.
set -euo pipefail
cd /app

mkdir -p delivery/logs execution/logs data/store data/store/ml backtest/reports
chmod -R a+rwX delivery/logs execution/logs data/store backtest/reports 2>/dev/null || true
# Imported journal labels + fitted model live on the bind-mounted volume so
# rebuilds do not wipe training progress or Model Lab uploads.
touch data/store/ml/.keep 2>/dev/null || true

# Seed candle CSVs from image-baked copies when the volume is empty so the
# first /api/candles response is immediate (no blocking yfinance on cold start).
SEED_SRC="${SEED_SRC:-/app/data/seed}"
if [ -d "$SEED_SRC" ]; then
  for f in "$SEED_SRC"/*.csv; do
    [ -f "$f" ] || continue
    base=$(basename "$f")
    dest="data/store/$base"
    if [ ! -s "$dest" ]; then
      cp -n "$f" "$dest" 2>/dev/null || cp "$f" "$dest"
      echo "[mayi] seeded $dest"
    fi
  done
fi

# Also accept seed files under /tmp/mayi-seed
if [ -d /tmp/mayi-seed ]; then
  for f in /tmp/mayi-seed/*.csv; do
    [ -f "$f" ] || continue
    base=$(basename "$f")
    dest="data/store/$base"
    if [ ! -s "$dest" ]; then
      cp "$f" "$dest"
      echo "[mayi] seeded $dest from /tmp"
    fi
  done
fi

exec "$@"
