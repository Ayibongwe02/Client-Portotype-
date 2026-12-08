# Ma-yi Sentinel — Investor Demo Prototype

Lightweight version of Ma-yi Sentinel prepared for **Render.com free plan**.

## What was changed for free-tier / presentation

- Removed large ML label files (~32 MB), 15-minute candle CSVs, logs, caches, `__pycache__`, test caches
- Kept essential seed 1h/4h CSVs + the fitted model so the UI has charts & signals on first boot
- `render.yaml` set to `plan: free`, no persistent disk
- `WORKER_HEAVY=false`, `ML_AUTO_RETRAIN=false`, scan interval 15 min, 3 pairs only
- All core demo features remain: React desk, signals, charts, monitor, model lab (read-only), alerts UI

## Deploy on Render (free)

1. Push this folder to a GitHub/GitLab repo (or upload as a zip and connect).
2. In Render Dashboard → **New** → **Blueprint** → connect the repo.
   Or: **New Web Service** → Docker → select the repo → Dockerfile path `./Dockerfile`.
3. Use the env vars already in `render.yaml` (or paste them manually).
4. Deploy. First build takes a few minutes (Node + Python layers).
5. Open the URL. After sleep (~15 min idle) the first request takes 30–60 s to wake.

## Local smoke test

```bash
docker build -t mayi-proto .
docker run --rm -p 8000:8000 mayi-proto
# open http://localhost:8000
```

## Notes for the presentation

- Free instances sleep; click the link a minute before the meeting so it is warm.
- Live yfinance data is used when possible; seed CSVs guarantee something is always visible.
- Execution / Telegram / OANDA are disabled by default (set secrets in dashboard if needed).
- For production later, switch plan to Starter+, re-enable disk + heavier settings.
