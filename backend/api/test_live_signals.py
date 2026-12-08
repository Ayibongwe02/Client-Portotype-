from datetime import datetime, timedelta, timezone

from api.live_signals import actionable_signals


def _signal(signal_id, pair, bar_time, *, outcome="pending", direction=1, timeframe="1h"):
    return {
        "id": signal_id,
        "pair": pair,
        "timeframe": timeframe,
        "bar_time": bar_time.isoformat(),
        "direction": direction,
        "fired": True,
        "outcome": outcome,
        "entry": 100.0,
        "sl": 99.0,
        "tp": 102.0,
    }


def test_actionable_signals_keep_only_newest_pending_per_pair_across_timeframes():
    now = datetime.now(timezone.utc)
    rows = [
        _signal(1, "EURUSD=X", now - timedelta(minutes=30), timeframe="1h"),
        _signal(2, "EURUSD=X", now - timedelta(minutes=10), direction=-1, timeframe="4h"),
        _signal(3, "GBPUSD=X", now - timedelta(minutes=5)),
    ]

    active = actionable_signals(rows, now=now)

    assert {row["id"] for row in active} == {2, 3}
    assert next(row for row in active if row["pair"] == "EURUSD=X")["direction"] == -1


def test_actionable_signals_exclude_closed_terminal_and_stale_rows():
    now = datetime.now(timezone.utc)
    rows = [
        _signal(1, "EURUSD=X", now - timedelta(minutes=5), outcome="win"),
        _signal(2, "GBPUSD=X", now - timedelta(minutes=5)),
        _signal(3, "USDJPY=X", now - timedelta(hours=3)),
    ]
    states = {"2": {"state": "SL_HIT"}}

    active = actionable_signals(rows, states, now=now)

    assert active == []


def test_signal_stays_actionable_for_two_bars_by_default():
    now = datetime.now(timezone.utc)
    rows = [_signal(1, "EURUSD=X", now - timedelta(minutes=100))]  # >1.25 bars old, <2
    assert [r["id"] for r in actionable_signals(rows, now=now)] == [1]
    rows = [_signal(2, "EURUSD=X", now - timedelta(minutes=130))]
    assert actionable_signals(rows, now=now) == []
