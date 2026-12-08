import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.ml import learner, monitor


def test_monitor_refresh_preserves_reroute_advisory(monkeypatch):
    now = pd.Timestamp.now(tz="UTC")
    candles = pd.DataFrame(
        {"Open": [100.0], "High": [101.0], "Low": [98.0], "Close": [99.0]},
        index=pd.DatetimeIndex([now - pd.Timedelta(hours=1)]),
    )
    candidate = {
        "state": "suggested",
        "from_direction": 1,
        "to_direction": -1,
        "confirmation_signal_id": 25,
        "confirmation_pattern": "bearish_engulfing",
        "confirmation_bar_time": (now - pd.Timedelta(hours=1)).isoformat(),
        "r_multiple": -0.8,
        "created_at": now.isoformat(),
    }

    monkeypatch.setattr(monitor, "_load_candles", lambda *_args: candles)
    monkeypatch.setattr(
        monitor,
        "_refresh_context_features",
        lambda *_args: {
            "trend": -1,
            "sr_score": 0.5,
            "volatility": "normal",
            "atr": 1.0,
            "last_close": 99.0,
            "last_bar_time": candles.index[-1].isoformat(),
        },
    )
    monkeypatch.setattr(learner, "get_learner", lambda: None)
    monkeypatch.setattr(monitor, "notify_verdict_change", lambda *_args: None)

    result = monitor.evaluate_open_trade(
        {
            "id": 12,
            "pair": "EURUSD=X",
            "timeframe": "1h",
            "bar_time": (now - pd.Timedelta(hours=2)).isoformat(),
            "direction": 1,
            "entry": 100.0,
            "sl": 90.0,
            "tp": 115.0,
            "risk": 10.0,
            "outcome": "pending",
            "live_status": {"reroute_candidate": candidate},
        },
        persist=False,
    )

    assert result["reroute_candidate"] == candidate
    assert result["verdict"] == "REROUTE_CANDIDATE"
