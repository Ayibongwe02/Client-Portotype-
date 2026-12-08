# Phases 5–7 skeleton notes (not fully implemented in this drop)

Phase 4 UI is complete. The following are intentional placeholders so the
implementing agent can continue without re-deriving the plan.

## Phase 5 — Label factory & calibrated ensemble
- Extend `backtest/engine.py` + parallel process pool (`joblib` /
  `concurrent.futures`), `HEAVY_JOB_CONCURRENCY=1`.
- Chronological purged walk-forward + embargo ≥ max holding period.
- Models: LightGBM + HistGradientBoosting + existing GBC + logistic baseline;
  sigmoid/isotonic calibration; Brier/log-loss/AUC; champion/challenger in
  `meta.json`; bump `FEATURE_VERSION`; pin `lightgbm` in both requirements files.
- Endpoints already stubbed for calibration/summary.

## Phase 6 — Regime, vol, drift, calendar
- Regime: trend strength / vol percentile or hmmlearn HMM → `regime_id`.
- Vol: `arch` GARCH(1,1) on 1h log returns, EWMA fallback → forecast ATR for
  alert distances.
- Drift: PSI per feature + live vs backtest hit-rate (display only).
- News calendar: free feed, fail-open, flag setups near high-impact events.
- Model Lab panels already render the slots.

## Phase 7 — Chronos-Bolt forecast
- `WITH_FORECAST` build arg, CPU torch + `chronos-forecasting`, weights baked
  under `/opt/models`, `HF_HUB_OFFLINE=1`.
- Features `fc_p_up`, `fc_drift_atr`, `fc_band_atr`, `fc_agree` only if ablation
  shows lift; otherwise informational tile.
- `FORECAST_ENABLED` default false; lazy singleton; never crash scan.

## Docker Hub
- Tags `api-<ver>` (lean) and `worker-<ver>` (`WITH_FORECAST=true`).
- Document Desktop CPU/RAM ≥ 11 cores / 3.4 GB.

See Upgrade Handover PDF for full acceptance criteria.
