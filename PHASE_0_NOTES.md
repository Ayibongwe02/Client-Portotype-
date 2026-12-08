# Phase 0 — Read notes (Ma-yi Sentinel upgrade)

## api/main.py
- Background loops start in `@app.on_event("startup")`: `_tape_watcher`, `_auto_retrain_loop`, `_auto_scan_loop`, `_live_monitor_loop`.
- `_tape_watcher` polls `signals.jsonl`, orders log, engine.log, kill-switch; broadcasts over `/ws/tape`.
- Price obtained via `data/candles.load_candles` (yfinance / alt providers) with in-memory cache and background refresh.
- `/api/monitor/*` and `/api/signals/{id}/live-status` use `engine.ml.monitor`.

## engine
- `trade_params.compute_trade_levels` returns entry/sl/tp using ATR(14) and optional swing.
- Score scale appears 0–100 (`EXEC_MIN_SCORE=50`).
- `pair_bias` computed in `api/pair_bias.py` from recent signals + candle structure.

## ML
- Labels in `bootstrap_labels.jsonl` schema; `set_outcome` path updates learner.
- Retrain triggers: interval + min new labels (env-gated).

## Delivery
- Telegram formatting in `delivery/alerts.py`; dedup via `alert_dedup.py`.

## Frontend
- Zustand store in `desk/store.ts`; pages switched via local state in `App.tsx`.
- Design tokens in `theme.tsx` / `styles.css` (tv-* classes).
- WebSocket consumption appears light / polling-heavy in current snapshot; Phase 3 adds alert handling on top of `/ws/tape`.

## container-* / data_store
- Appear to be copies of backend folders for legacy container layouts. Prefer `backend/` paths; do not edit container-* unless confirmed live.

## Baseline
- Existing pytest suite and `npm run typecheck` should be run by the implementer after pull; not executed in this automated pass due to missing full runtime deps in the sandbox.
