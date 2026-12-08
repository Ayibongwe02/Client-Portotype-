# Changelog — Phase 4 (Glance + new pages)

## Frontend
- **Glance mode** (`desk/GlancePage.tsx`): action cards sorted by urgency
  (ABANDON → ENTER → GET_READY → ACTIVE → WEAKENING → WATCHING…), each with
  verdict text+icon+colour, distance-to-entry in ATR, calibrated win-prob
  (band placeholder until Phase 5 conformal), invalidation, time-in-state,
  mini sparkline, feed-freshness badge. Pair×TF heatmap above the list.
  Keyboard **G** toggles Glance ↔ Desk; preference persisted in localStorage.
- **New pages** (TopBar nav):
  - Alerts — history from `/api/alerts`, ack, local journal notes
  - Performance — live vs backtest summary, by-pattern table, calibration placeholder
  - Model Lab — champion, importance, drift/forecast status panels
  - Risk & Calendar — open exposure, daily count stub, fail-open calendar
- View type extended; full-page views span chart+triage columns.
- Theme and design tokens preserved; no new chart library (bundle stays lean).

## Backend
- `GET /api/performance/summary` — live OOS counts + by-pattern from signal log
- `GET /api/performance/calibration` — stub until Phase 5
- `GET /api/model/lab` — learner status, optional feature_importance, forecast flags
- `GET /api/risk` — open setup count/pairs
- `GET /api/calendar` — fail-open stub (Phase 6 wires feed)

## Non-negotiables
- No accuracy claims that are not out-of-sample
- Calendar and drift are display-only; never gate scan/learn
- Existing desk / deep / monitor paths unchanged

## Acceptance (Phase 4)
- Glance readable on laptop and phone width; all states have text labels
- Typecheck/build expected to pass (no new heavy deps)
- No regressions to existing desk behaviour
