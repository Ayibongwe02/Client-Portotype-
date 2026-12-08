# Changelog — Phases 1–3 (Upgrade Handover)

## Phase 1 — Split api and worker
- `ROLE` env: `api` | `worker` | `all` (default `all` for Render/lean).
- `worker/main.py` + `start-worker.sh` run loops without HTTP.
- `api/main.py` startup gated by ROLE; tape watcher always on for api/all.
- Extended `/api/health` with `worker_heartbeat_age_sec`, `price_feed_age_sec`, `role`.
- `docker-compose.yml` rewritten: `api` (768 MB / 2 CPU) + `worker` (2200 MB / 9 CPU).
- Both Dockerfiles: `ARG WITH_FORECAST`, `ROLE`, `WORKER_HEAVY`, alert env defaults.
- `render.yaml`: `ROLE=all`, `WORKER_HEAVY=false`.

## Phase 2 — Signal state machine and fast monitor
- New module `engine/alert_state.py`: states WATCHING → GET_READY → ENTER → ACTIVE → WEAKENING / ABANDON / terminal.
- ATR-based arm/rearm/chase, hysteresis, stale-feed suppression, cooldowns, atomic state persistence.
- Event schema written to `delivery/logs/alerts.jsonl`.
- Fast loop `worker/alert_loop.py` ticks every `ALERT_TICK_SEC`.
- Endpoints: `GET /api/signals/states`, `GET /api/alerts`, `POST /api/alerts/{id}/ack`, alert-settings.
- Unit tests in `engine/test_alert_state.py`.

## Phase 3 — Alert delivery (sound, Telegram)
- Frontend `desk/sounds.ts`: pure-math 1.000 s samples for ready / enter / abandon; peak ≤ 0.72; cosine fade.
- Playback via AudioBuffer; unlock on first pointerdown; WS `/ws/tape` listener plays on `type=alert`.
- Telegram: `format_alert_state_message` + `send_alert_event` for actionable states.
- Alert tape watcher tails `alerts.jsonl` and broadcasts over the existing websocket.

## Non-negotiables preserved
- No gating of scan/learn on model health.
- No synthetic data as live (simulator flag `PRICE_FEED=sim` only).
- Candle freshness reporting untouched.
- `EXECUTE_ENABLED` remains false by default.
