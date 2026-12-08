# Changelog — Phases 5–7

## Phase 5 — Label factory and calibrated ensemble
- `engine/ml/label_factory.py` writes `factory_labels.jsonl` in the bootstrap schema. Parallel process pool, worker count `min(cpu-3, jobs)`, held by `heavy_lock` (`HEAVY_JOB_CONCURRENCY=1`).
- `engine/ml/ensemble.py` evaluates logistic regression + HistGradientBoosting (+ LightGBM if installed) on chronological purged folds with an embargo. Sigmoid calibration below 1,000 rows, isotonic at or above. Brier, log loss, AUC, reliability bins.
- Report: `engine/ml/ensemble_report.json`. Promotion is recorded only; the live model is not replaced and scanning is never gated.
- `POST /api/ml/ensemble/evaluate`
- `GET /api/performance/summary` includes factory win rate when labels exist.
- `GET /api/performance/calibration` reads the ensemble report.

## Phase 6 — Regime, volatility, drift, calendar
- `engine/regime.py` — trend-strength / vol-percentile rules; HMM only if `hmmlearn` imports.
- `engine/volatility.py` — GARCH(1,1) via `arch` when present, else EWMA. Returns sigma and forecast ATR.
- `engine/drift.py` — PSI and live vs backtest hit rate. `gates_scanning` is always false.
- `engine/calendar_feed.py` — weekly JSON feed, file cache, fail-open.
- `GET /api/regime`, `GET /api/volatility`, `GET /api/calendar`.

## Phase 7 — Optional forecast
- `engine/ml/forecast.py`. `FORECAST_ENABLED` defaults false.
- Chronos-Bolt loads only when the flag is on and `chronos` + torch import. Otherwise `fc_available=0` and the rest of the system is unchanged.
- SQLite cache keyed by pair, timeframe, bar time, model id.
- `ablation()` writes `forecast_ablation.json`. Features are not fed to the live model unless the report says both AUC and Brier improved.
- Model Lab `GET /api/model/lab` now includes challenger metrics, forecast status, and the ablation file.

## Tests
`engine/test_phase5_7.py` covers label schema, embargo gap, purged ensemble, regime, EWMA vol, PSI, forecast-off, heavy lock, and calendar flagging. No network and no torch.

## Still operator-side
- Installing lightgbm / arch / hmmlearn / CPU torch + chronos on the worker image (`WITH_FORECAST=true`).
- Docker Hub push of the two tags.
- A real label-factory run needs candle history (yfinance or a broker key).
