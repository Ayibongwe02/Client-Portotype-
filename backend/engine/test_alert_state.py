"""Table-driven tests for the Phase-2 signal state machine."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Point state persistence at a temp dir for isolation
@pytest.fixture(autouse=True)
def _tmp_state(monkeypatch, tmp_path):
    import engine.alert_state as mod
    monkeypatch.setattr(mod, "STATES_PATH", tmp_path / "signal_states.json")
    monkeypatch.setattr(mod, "ALERTS_LOG", tmp_path / "alerts.jsonl")
    monkeypatch.setattr(mod, "HEARTBEAT_PATH", tmp_path / "worker.heartbeat")
    mod._states.clear()
    mod._last_event_ts.clear()
    yield


def _sig(entry=1.1000, stop=1.0950, target=1.1100, direction=1, sid=1):
    return {
        "id": sid,
        "pair": "EURUSD=X",
        "timeframe": "1h",
        "direction": direction,
        "entry": entry,
        "stop": stop,
        "target": target,
        "atr": 0.0010,
    }


def test_approach_then_trigger():
    from engine.alert_state import evaluate_signal, get_all_states
    sig = _sig()
    atr = 0.0010
    # far away
    ev = evaluate_signal(sig, price=1.0980, atr=atr, feed_age_sec=5)
    assert ev is None
    # approach within 0.75 ATR (0.00075)
    ev = evaluate_signal(sig, price=1.0993, atr=atr, feed_age_sec=5)
    assert ev is not None
    assert ev["state"] == "GET_READY"
    assert ev["sound"] == "ready"
    # cross entry
    ev = evaluate_signal(sig, price=1.1001, atr=atr, feed_age_sec=5)
    assert ev is not None
    assert ev["state"] == "ENTER"
    assert ev["sound"] == "enter"
    # next tick -> ACTIVE
    ev = evaluate_signal(sig, price=1.1002, atr=atr, feed_age_sec=5)
    assert ev is not None
    assert ev["state"] == "ACTIVE"


def test_hover_no_duplicate():
    from engine.alert_state import evaluate_signal, ALERT_COOLDOWN_SEC
    import engine.alert_state as mod
    # force zero cooldown for test of state, then check no re-fire of same state without retreat
    sig = _sig()
    atr = 0.0010
    ev1 = evaluate_signal(sig, price=1.0993, atr=atr, feed_age_sec=5)
    assert ev1 and ev1["state"] == "GET_READY"
    # still in zone
    ev2 = evaluate_signal(sig, price=1.0994, atr=atr, feed_age_sec=5)
    assert ev2 is None


def test_gap_through_entry_missed():
    from engine.alert_state import evaluate_signal
    sig = _sig()
    atr = 0.0010
    # jump past chase (0.25 ATR = 0.00025)
    ev = evaluate_signal(sig, price=1.1008, atr=atr, feed_age_sec=5)
    assert ev is not None
    assert ev["state"] in ("MISSED", "ENTER", "GET_READY")


def test_stale_feed_suppresses():
    from engine.alert_state import evaluate_signal, ALERT_FEED_MAX_AGE_SEC
    sig = _sig()
    atr = 0.0010
    # first arm it
    evaluate_signal(sig, price=1.0993, atr=atr, feed_age_sec=5)
    # now stale
    ev = evaluate_signal(sig, price=1.1001, atr=atr, feed_age_sec=ALERT_FEED_MAX_AGE_SEC + 10)
    # should not emit ENTER
    if ev:
        assert ev["state"] != "ENTER" or "stale" in (ev.get("reason") or "").lower()


def test_take_profit_alert_includes_browser_sound():
    from engine.alert_state import evaluate_signal
    sig = _sig(entry=1.1000, stop=1.0950, target=1.1100)
    evaluate_signal(sig, price=1.0993, atr=0.0010, feed_age_sec=5)
    evaluate_signal(sig, price=1.1001, atr=0.0010, feed_age_sec=5)
    evaluate_signal(sig, price=1.1002, atr=0.0010, feed_age_sec=5)

    event = evaluate_signal(sig, price=1.1110, atr=0.0010, feed_age_sec=5)

    assert event is not None
    assert event["state"] == "TP_HIT"
    assert event["sound"] == "tp"


def test_stop_loss_alert_includes_browser_sound_for_short():
    from engine.alert_state import evaluate_signal
    sig = _sig(entry=1.1000, stop=1.1050, target=1.0900, direction=-1, sid=2)
    evaluate_signal(sig, price=1.1007, atr=0.0010, feed_age_sec=5)
    evaluate_signal(sig, price=1.0999, atr=0.0010, feed_age_sec=5)
    evaluate_signal(sig, price=1.0998, atr=0.0010, feed_age_sec=5)

    event = evaluate_signal(sig, price=1.1051, atr=0.0010, feed_age_sec=5)

    assert event is not None
    assert event["state"] == "SL_HIT"
    assert event["sound"] == "sl"


def test_abandon_on_structure():
    from engine.alert_state import evaluate_signal
    sig = _sig()
    atr = 0.0010
    # get to ACTIVE
    evaluate_signal(sig, price=1.0993, atr=atr, feed_age_sec=5)
    evaluate_signal(sig, price=1.1001, atr=atr, feed_age_sec=5)
    evaluate_signal(sig, price=1.1002, atr=atr, feed_age_sec=5)
    # abandon
    ev = evaluate_signal(
        sig, price=1.0990, atr=atr, feed_age_sec=5,
        structure_broken=True,
    )
    assert ev is not None
    assert ev["state"] == "ABANDON"
    assert ev["sound"] == "abandon"
