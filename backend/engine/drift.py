"""Phase 6 — population stability index and live vs backtest hit-rate.

Display only. Callers must not halt scanning or learning on these numbers.
"""
from __future__ import annotations

import numpy as np


def population_stability_index(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """PSI between two 1-d samples.  <0.1 stable, 0.1–0.25 moderate, >0.25 shift."""
    e = np.asarray(expected, dtype=float)
    a = np.asarray(actual, dtype=float)
    e = e[np.isfinite(e)]
    a = a[np.isfinite(a)]
    if len(e) < 5 or len(a) < 5:
        return float("nan")
    qs = np.quantile(e, np.linspace(0, 1, bins + 1))
    qs[0] = -np.inf
    qs[-1] = np.inf
    # unique edges
    # quantile edges can collapse; fall back to equal-width on expected range
    if len(np.unique(qs[1:-1])) < 2:
        lo, hi = float(np.min(e)), float(np.max(e))
        if hi <= lo:
            return 0.0
        qs = np.linspace(lo, hi, bins + 1)
        qs[0] = -np.inf
        qs[-1] = np.inf
    e_counts = np.histogram(e, bins=qs)[0].astype(float)
    a_counts = np.histogram(a, bins=qs)[0].astype(float)
    e_pct = e_counts / e_counts.sum()
    a_pct = a_counts / max(a_counts.sum(), 1.0)
    e_pct = np.clip(e_pct, 1e-4, None)
    a_pct = np.clip(a_pct, 1e-4, None)
    e_pct = e_pct / e_pct.sum()
    a_pct = a_pct / a_pct.sum()
    return float(np.sum((a_pct - e_pct) * np.log(a_pct / e_pct)))


def psi_by_feature(reference_X: np.ndarray, live_X: np.ndarray, names: list[str]) -> list[dict]:
    rows = []
    if reference_X.size == 0 or live_X.size == 0:
        return rows
    n = min(reference_X.shape[1], live_X.shape[1], len(names))
    for i in range(n):
        val = population_stability_index(reference_X[:, i], live_X[:, i])
        status = "unknown"
        if np.isfinite(val):
            status = "ok" if val < 0.1 else ("watch" if val < 0.25 else "shift")
        rows.append({"feature": names[i], "psi": None if not np.isfinite(val) else round(float(val), 4), "status": status})
    return rows


def hit_rate(outcomes: list[str]) -> dict:
    closed = [o for o in outcomes if o in ("win", "loss")]
    if not closed:
        return {"n": 0, "hit_rate": None}
    wins = sum(1 for o in closed if o == "win")
    return {"n": len(closed), "hit_rate": round(wins / len(closed), 4)}


def live_vs_backtest(live_outcomes: list[str], backtest_outcomes: list[str]) -> dict:
    live = hit_rate(live_outcomes)
    bt = hit_rate(backtest_outcomes)
    gap = None
    if live["hit_rate"] is not None and bt["hit_rate"] is not None:
        gap = round(live["hit_rate"] - bt["hit_rate"], 4)
    return {"live": live, "backtest": bt, "gap": gap, "gates_scanning": False}
