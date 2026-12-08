"""Phase 5–7 unit tests on fixed data. No network, no torch."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.drift import live_vs_backtest, population_stability_index
from engine.ml.ensemble import evaluate, purged_folds, rows_to_xy
from engine.ml.forecast import features_from_quantiles, forecast_closes, missing
from engine.ml.heavy_lock import heavy_job
from engine.ml.label_factory import trade_to_label
from engine.regime import classify_regime
from engine.volatility import ewma_sigma, forecast_vol


def test_trade_to_label_schema():
    row = trade_to_label(
        {
            "pair": "EURUSD=X",
            "timeframe": "1h",
            "bar_time": "2026-01-01T00:00:00+00:00",
            "pattern": "engulfing",
            "direction": 1,
            "score": 70,
            "entry": 1.1,
            "sl": 1.09,
            "tp": 1.12,
            "risk": 0.01,
            "rr": 1.5,
            "outcome": "win",
            "pnl_r": 1.5,
        },
        1,
    )
    assert row["outcome"] == "win"
    assert row["meta"]["seed"] == "label_factory"
    assert row["meta"]["bootstrap"] is True
    assert trade_to_label({"outcome": "pending", "score": 1}, 2) == {}


def test_purged_folds_have_embargo_gap():
    folds = purged_folds(200, n_splits=3, embargo=48)
    assert folds
    for train_idx, test_idx in folds:
        assert train_idx[-1] <= test_idx[0] - 48
        assert train_idx[0] == 0 or train_idx[0] < test_idx[0]


def test_ensemble_oos_on_separable_rows():
    rows = []
    for i in range(80):
        win = i % 2 == 0
        score = 80 if win else 20
        rows.append({
            "pair": "EURUSD=X",
            "timeframe": "1h",
            "bar_time": f"2026-01-{(i % 27) + 1:02d}T{i % 24:02d}:00:00+00:00",
            "pattern": "tweezer_bottom" if win else "tweezer_top",
            "direction": 1 if win else -1,
            "final_score": score,
            "raw_score": score,
            "trend": 1 if win else -1,
            "sr_score": 0.8 if win else 0.2,
            "volatility": "normal",
            "rr": 1.5,
            "outcome": "win" if win else "loss",
            "meta": {"regime": "with_long_trend"},
        })
    X, y, _ = rows_to_xy(rows)
    assert len(y) == 80
    report = evaluate(rows, embargo=5)
    assert report["available"] is True
    assert report["brier"] is not None
    assert report["calibration"]


def test_regime_and_vol_on_fixed_series():
    rng = np.random.default_rng(0)
    # uptrend
    steps = 0.002 + rng.normal(0, 0.001, 120)
    close = pd.Series(100 * np.exp(np.cumsum(steps)))
    reg = classify_regime(close)
    assert reg["ok"] is True
    assert reg["regime_id"] in (0, 1, 2)
    vol = forecast_vol(close)
    assert vol["ok"] is True
    assert vol["forecast_atr"] > 0
    sig = ewma_sigma(np.diff(np.log(close.to_numpy())))
    assert sig > 0


def test_regime_short_series_fails_open():
    out = classify_regime(pd.Series([1.0, 1.1, 1.2]))
    assert out["ok"] is False


def test_psi_identical_is_near_zero_and_shift_is_larger():
    rng = np.random.default_rng(1)
    a = rng.normal(0, 1, 500)
    b = rng.normal(0, 1, 500)
    c = rng.normal(3, 1, 500)
    psi_same = population_stability_index(a, b)
    psi_shift = population_stability_index(a, c)
    assert psi_same < 0.15
    assert psi_shift > psi_same
    cmp = live_vs_backtest(["win", "win", "loss"], ["loss", "loss", "win"])
    assert cmp["gates_scanning"] is False
    assert abs(cmp["live"]["hit_rate"] - (2 / 3)) < 1e-3


def test_forecast_disabled_by_default(monkeypatch):
    monkeypatch.delenv("FORECAST_ENABLED", raising=False)
    out = forecast_closes("EURUSD=X", "1h", np.linspace(1, 1.1, 64), 0.001, 1, "t")
    assert out["fc_available"] == 0
    q = np.array([[1.11, 1.12, 1.15], [1.12, 1.13, 1.16]])
    feats = features_from_quantiles(1.10, q, 0.01, 1)
    assert feats["fc_available"] == 1
    assert feats["fc_p_up"] == 1.0
    assert feats["fc_agree"] == 1
    assert missing("x")["fc_available"] == 0


def test_heavy_lock_blocks_second_job(tmp_path, monkeypatch):
    from engine.ml import heavy_lock as hl

    monkeypatch.setattr(hl, "LOCK_PATH", tmp_path / "heavy.lock")
    with hl.heavy_job("backtest"):
        try:
            with hl.heavy_job("forecast_backfill"):
                raised = False
        except RuntimeError:
            raised = True
    assert raised is True


def test_calendar_normalise_and_flag():
    from engine.calendar_feed import _normalise, flag_near_event
    from datetime import datetime, timedelta, timezone

    events = _normalise([
        {"title": "CPI", "country": "USD", "impact": "High", "date": "not-a-date"},
    ])
    assert events[0]["impact"] == "high"
    soon = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    flagged = flag_near_event("EURUSD=X", [
        {"title": "NFP", "currency": "USD", "impact": "high", "ts": soon},
        {"title": "AU jobs", "currency": "AUD", "impact": "high", "ts": soon},
    ])
    assert len(flagged) == 1
    assert flagged[0]["currency"] == "USD"
    json.dumps(flagged)  # serialisable
