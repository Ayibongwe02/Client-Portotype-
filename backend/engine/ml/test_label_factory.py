import json

import pandas as pd

from engine.ml import label_factory


def _trade(score, outcome, index):
    return {
        "pair": "EURUSD=X",
        "timeframe": "1h",
        "bar_time": pd.Timestamp("2026-10-01", tz="UTC") + pd.Timedelta(hours=index),
        "pattern": "tweezer",
        "direction": 1 if score > 0 else -1,
        "score": score,
        "entry": 1.1,
        "sl": 1.09,
        "tp": 1.12,
        "risk": 0.01,
        "rr": 1.5,
        "outcome": outcome,
        "pnl_r": 1.5 if outcome == "win" else -1.0,
    }


def test_factory_refuses_to_turn_fetch_failures_into_synthetic_labels(monkeypatch):
    def fail_fetch(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr("data.candles.fetch_history", fail_fetch)
    result = label_factory._one_pair(("EURUSD=X", "1h", "60d", 55.0))
    assert result["n"] == 0
    assert result["labels"] == []
    assert "provider unavailable" not in result["error"]


def test_cached_factory_never_fetches_and_excludes_future_bars(monkeypatch):
    from data import candles

    now = pd.Timestamp.now(tz="UTC")
    current_hour = now.floor("h")
    index = pd.date_range(
        start=current_hour - pd.Timedelta(hours=3),
        periods=7,
        freq="h",
    )
    cached = pd.DataFrame(
        {"Open": 1.0, "High": 1.1, "Low": 0.9, "Close": 1.0, "Volume": 0.0},
        index=index,
    )
    seen = {}

    class FakeResult:
        trades = []

        def summary(self):
            return {}

    def fake_backtest(pair, timeframe, *, df, config):
        seen["latest_bar"] = df.index.max()
        return FakeResult()

    monkeypatch.setattr(candles, "_cache_age_sec", lambda pair, timeframe: 60.0)
    monkeypatch.setattr(candles, "_STALE_CACHE_MAX_AGE_SEC", 3600.0)
    monkeypatch.setattr(candles, "load_cached", lambda pair, timeframe: cached)
    monkeypatch.setattr(
        candles,
        "fetch_history",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network fetch called")),
    )
    monkeypatch.setattr("backtest.engine.run_backtest", fake_backtest)

    result = label_factory._one_pair(("EURUSD=X", "1h", "60d", 0.0, True))

    assert result["n"] == 0
    assert seen["latest_bar"] == current_hour - pd.Timedelta(hours=1)


def test_factory_default_output_is_loaded_by_learner():
    from engine.ml import learner

    assert label_factory.DEFAULT_OUT == learner.FACTORY_LABELS_PATH


def test_heavy_lock_reports_active_label_factory(monkeypatch, tmp_path):
    from engine.ml import heavy_lock

    lock_path = tmp_path / "heavy.lock"
    monkeypatch.setattr(heavy_lock, "LOCK_PATH", lock_path)
    lock_path.write_text("label_factory", encoding="utf-8")

    assert heavy_lock.active_job() == "label_factory"


def test_factory_score_filter_keeps_strong_wins_and_losses(monkeypatch):
    class FakeResult:
        trades = [
            _trade(80.0, "win", 0),
            _trade(-72.0, "loss", 1),
            _trade(42.0, "win", 2),
            _trade(90.0, "pending", 3),
        ]

        def summary(self):
            return {"n_trades": 4}

    monkeypatch.setattr("data.candles.fetch_history", lambda *a, **k: pd.DataFrame({"Close": [1.0]}))
    monkeypatch.setattr("backtest.engine.run_backtest", lambda *a, **k: FakeResult())
    result = label_factory._one_pair(("EURUSD=X", "1h", "60d", 55.0))

    assert result["n"] == 2
    assert {row["outcome"] for row in result["labels"]} == {"win", "loss"}
    assert all(abs(row["final_score"]) >= 55 for row in result["labels"])


def test_factory_writes_closed_mixed_outcomes_only(tmp_path, monkeypatch):
    from engine.ml import heavy_lock

    monkeypatch.setattr(heavy_lock, "LOCK_PATH", tmp_path / "heavy.lock")
    monkeypatch.setattr(label_factory, "_one_pair", lambda job: {
        "pair": job[0], "timeframe": job[1], "n": 2,
        "labels": [
            label_factory.trade_to_label(_trade(80, "win", 0), 1),
            label_factory.trade_to_label(_trade(-70, "loss", 1), 2),
        ],
    })
    output = tmp_path / "generated.jsonl"
    report = label_factory.run_factory(
        pairs=["EURUSD=X"], timeframes=["1h"], period="60d",
        out_path=output, parallel=False,
    )
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert report["n_labels"] == 2
    assert {row["outcome"] for row in rows} == {"win", "loss"}


def test_cached_factory_defaults_to_separate_preview_file(tmp_path, monkeypatch):
    from engine.ml import heavy_lock

    monkeypatch.setattr(heavy_lock, "LOCK_PATH", tmp_path / "heavy.lock")
    original = tmp_path / "factory_labels.jsonl"
    original.write_text("existing labels\n", encoding="utf-8")
    preview = tmp_path / "factory_labels_cached_preview.jsonl"
    monkeypatch.setattr(label_factory, "DEFAULT_OUT", original)
    monkeypatch.setattr(label_factory, "CACHED_PREVIEW_OUT", preview)
    monkeypatch.setattr(label_factory, "_one_pair", lambda job: {
        "pair": job[0], "timeframe": job[1], "n": 0, "labels": [],
    })

    report = label_factory.run_factory(
        pairs=["EURUSD=X"],
        timeframes=["1h"],
        parallel=False,
        cached_only=True,
    )

    assert report["cached_only"] is True
    assert report["path"] == str(preview)
    assert preview.exists()
    assert original.read_text(encoding="utf-8") == "existing labels\n"


def test_factory_preserves_backtest_feature_metadata():
    from backtest.engine import TradeRecord

    trade = TradeRecord(
        pair="EURUSD=X",
        timeframe="1h",
        bar_time="2026-10-01T00:00:00+00:00",
        pattern="tweezer",
        direction=1,
        score=80.0,
        entry=1.1,
        sl=1.09,
        tp=1.12,
        risk=0.01,
        rr=1.5,
        outcome="win",
        meta={
            "regime": "with_long_trend",
            "zone": "demand_fresh",
            "pattern_hits": ["doji", "tweezer"],
            "candle_shape": {"body_to_range": 0.1},
            "trend": 1,
            "sr_score": 0.8,
            "volatility": "normal",
        },
    )

    label = label_factory.trade_to_label(trade, 1)

    assert label["meta"]["pattern_hits"] == ["doji", "tweezer"]
    assert label["meta"]["candle_shape"]["body_to_range"] == 0.1
    assert label["trend"] == 1
    assert label["sr_score"] == 0.8
