"""Phase 6 — regime classifier.

Default path is a robust rule model (trend strength + volatility percentile).
If hmmlearn is installed, a 2-state Gaussian HMM can be requested. Output is
display-only and optional features; it never gates scanning.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _log_returns(close: pd.Series) -> np.ndarray:
    c = close.astype(float)
    r = np.log(c / c.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
    return r.to_numpy()


def classify_regime(close: pd.Series, lookback: int = 48) -> dict[str, Any]:
    """Return regime_id and probability from the latest window.

    regime_id:
      0 quiet/range, 1 trend, 2 high-vol
    """
    px = close.astype(float).dropna()
    if len(px) < max(20, lookback // 2):
        return {"ok": False, "regime_id": None, "probability": None, "label": "unknown", "reason": "short series"}
    window = px.iloc[-lookback:]
    ret = _log_returns(window)
    if len(ret) < 10:
        return {"ok": False, "regime_id": None, "probability": None, "label": "unknown", "reason": "short returns"}
    # Trend strength: absolute drift / realised vol
    drift = float(np.mean(ret))
    vol = float(np.std(ret) + 1e-12)
    strength = abs(drift) / vol * np.sqrt(len(ret))
    # Vol percentile vs a longer history
    long_ret = _log_returns(px.iloc[-min(len(px) - 1, lookback * 6):])
    roll = pd.Series(long_ret).rolling(max(8, lookback // 4)).std().dropna()
    cur_vol = float(np.std(ret))
    if len(roll) >= 5:
        pct = float((roll.to_numpy() <= cur_vol).mean())
    else:
        pct = 0.5
    if pct >= 0.8:
        regime_id, label = 2, "high_vol"
        prob = min(0.95, 0.55 + (pct - 0.8))
    elif strength >= 1.5:
        regime_id, label = 1, "trend"
        prob = min(0.95, 0.5 + strength / 10.0)
    else:
        regime_id, label = 0, "range"
        prob = min(0.9, 0.45 + (1.5 - strength) / 5.0)
    return {
        "ok": True,
        "regime_id": int(regime_id),
        "label": label,
        "probability": round(float(prob), 3),
        "trend_strength": round(float(strength), 3),
        "vol_percentile": round(float(pct), 3),
        "method": "rules",
    }


def try_hmm(close: pd.Series, n_states: int = 2) -> dict[str, Any]:
    """Optional HMM. Falls back to rules if hmmlearn is missing or fit fails."""
    try:
        from hmmlearn.hmm import GaussianHMM
    except Exception:
        out = classify_regime(close)
        out["hmm"] = "unavailable"
        return out
    rets = _log_returns(close).reshape(-1, 1)
    if len(rets) < 40:
        out = classify_regime(close)
        out["hmm"] = "short_series"
        return out
    try:
        model = GaussianHMM(n_components=n_states, covariance_type="diag", n_iter=50, random_state=7)
        model.fit(rets)
        states = model.predict(rets)
        last = int(states[-1])
        # Map higher-variance state to high_vol
        vars_ = [float(np.var(rets[states == s])) if np.any(states == s) else 0.0 for s in range(n_states)]
        label = "high_vol" if last == int(np.argmax(vars_)) else "calm"
        return {
            "ok": True,
            "regime_id": last,
            "label": label,
            "probability": None,
            "method": "hmm",
            "n_states": n_states,
        }
    except Exception as e:
        out = classify_regime(close)
        out["hmm_error"] = str(e)
        return out
