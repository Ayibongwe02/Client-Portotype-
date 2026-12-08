"""Phase 6 — next-period volatility.

Prefer GARCH(1,1) via `arch` when installed. Otherwise EWMA on 1h log returns.
Output is a forecast sigma and a forecast ATR (sigma * price * sqrt(bars)).
Never raises into the caller.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ewma_sigma(log_returns: np.ndarray, lam: float = 0.94) -> float:
    r = np.asarray(log_returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 5:
        return float("nan")
    var = float(np.var(r[: min(20, len(r))]))
    for x in r:
        var = lam * var + (1 - lam) * float(x) * float(x)
    return float(np.sqrt(max(var, 0.0)))


def forecast_vol(close: pd.Series, horizon_bars: int = 1) -> dict:
    px = close.astype(float).dropna()
    if len(px) < 30:
        return {"ok": False, "reason": "short series", "sigma": None, "forecast_atr": None}
    log_r = np.log(px / px.shift(1)).replace([np.inf, -np.inf], np.nan).dropna().to_numpy()
    last = float(px.iloc[-1])
    method = "ewma"
    sigma = ewma_sigma(log_r)
    try:
        from arch import arch_model

        # arch wants percent returns for numerical stability
        am = arch_model(log_r * 100.0, vol="Garch", p=1, q=1, mean="Zero", rescale=False)
        res = am.fit(disp="off", show_warning=False)
        f = res.forecast(horizon=max(1, horizon_bars))
        # variance is in percent^2
        var = float(f.variance.values[-1, -1])
        sigma = float(np.sqrt(max(var, 0.0)) / 100.0)
        method = "garch11"
    except Exception:
        method = "ewma"
    if not np.isfinite(sigma):
        return {"ok": False, "reason": "sigma not finite", "sigma": None, "forecast_atr": None, "method": method}
    # ATR-like price distance for the horizon
    forecast_atr = float(last * sigma * np.sqrt(max(1, horizon_bars)))
    return {
        "ok": True,
        "method": method,
        "sigma": round(sigma, 8),
        "forecast_atr": round(forecast_atr, 8),
        "horizon_bars": int(horizon_bars),
        "last_price": last,
    }
