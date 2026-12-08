# Review fixes (Dec 2026)

- **ML**: `PATTERN_MAP` now matches the engine's real pattern names (was encoding every pattern as 0). Replaced noise features (hour, day-of-week) with structure/zone agreement. `FEATURE_VERSION` 3 (old model auto-discarded, retrains on next run).
- **Edge gate** (`engine/edge_gate.py`): newest-bar signals are published only if their pattern x regime x pair bucket has non-negative shrunk expectancy (min n=20; fails open when history is thin). Decision stored in `meta.edge_gate`. Env: `EDGE_GATE_ENABLED`, `EDGE_GATE_MIN_N`, `EDGE_GATE_MIN_EXPECTANCY_R`, `EDGE_GATE_SHRINK_K`.
- **Performance API/UI**: uses the full de-duplicated log (was newest 500 rows); adds expectancy (R) and gate status per pattern.
- **^DJI / ^STOXX50E**: index tickers get a 30d window for 1h (5d gave 25-41 bars < 60 minimum, so they were skipped every scan).
- **Freshness window**: 2.0 bars by default (was 1.25). Env `ACTIONABLE_MAX_AGE_BARS`.
- **Scan timing**: auto-scan wakes just after each bar close (`AUTO_SCAN_ALIGN_TO_BAR`, `AUTO_SCAN_BAR_OFFSET_SEC`).
- **Scores**: soft clip above 60 instead of hard clip at 100 (scores <= 60, and so the 40 threshold, are unchanged).
- **Alert cooldown bug**: first alert sound after a fresh boot was silenced.

Not changed (needs you): set `TWELVE_DATA_API_KEY` in `.env`; the code cannot fix yfinance delays.
