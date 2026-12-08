from datetime import datetime, timedelta, timezone

import logger
import pytest


def _create_pair(tmp_path, monkeypatch, *, r_multiple=-0.8, status_age_sec=0, new_direction=-1):
    monkeypatch.setattr(logger, "_log_path", tmp_path / "signals.jsonl")
    monkeypatch.setattr(logger, "_terminalize_alert_state", lambda *_args: None)
    now = datetime.now(timezone.utc)
    old_bar = now - timedelta(hours=2)
    new_bar = now - timedelta(hours=1)

    original_id = logger.log_signal(
        pair="EURUSD=X",
        timeframe="1h",
        bar_time=old_bar.isoformat(),
        pattern="bullish_engulfing",
        direction=1,
        final_score=65,
        fired=True,
        entry=1.1,
        sl=1.09,
        tp=1.115,
        risk=0.01,
        supersede_pair=False,
        meta={"live": True},
    )
    logger.update_live_status(
        original_id,
        {
            "ts": (now - timedelta(seconds=status_age_sec)).isoformat(),
            "mtm": {"r_multiple": r_multiple},
        },
    )

    confirmation_id = logger.log_signal(
        pair="EURUSD=X",
        timeframe="1h",
        bar_time=new_bar.isoformat(),
        pattern="bearish_engulfing",
        direction=new_direction,
        final_score=-68,
        fired=True,
        entry=1.09,
        sl=1.10,
        tp=1.075,
        risk=0.01,
        supersede_pair=True,
        meta={"live": True},
    )
    rows = {int(row["id"]): row for row in logger._load_all()}
    return rows[original_id], rows[confirmation_id]


def test_fresh_opposite_signal_at_exit_threshold_attaches_advisory_without_flipping_trade(
    tmp_path, monkeypatch
):
    original, confirmation = _create_pair(tmp_path, monkeypatch)

    assert original["outcome"] == "pending"
    assert original["direction"] == 1
    candidate = original["live_status"]["reroute_candidate"]
    assert candidate["state"] == "suggested"
    assert candidate["from_direction"] == 1
    assert candidate["to_direction"] == -1
    assert candidate["confirmation_signal_id"] == confirmation["id"]
    assert candidate["confirmation_pattern"] == "bearish_engulfing"
    assert candidate["confirmation_bar_time"] == confirmation["bar_time"]
    assert candidate["r_multiple"] == -0.8
    assert confirmation["outcome"] == "superseded"
    assert confirmation["meta"]["reroute_confirmation_for"] == original["id"]


@pytest.mark.parametrize(
    ("r_multiple", "status_age_sec"),
    [
        (-0.79, 0),
        (-0.8, logger._REROUTE_STATUS_MAX_AGE_SEC + 1),
    ],
)
def test_reroute_requires_threshold_and_fresh_monitor_status(
    tmp_path, monkeypatch, r_multiple, status_age_sec
):
    original, confirmation = _create_pair(
        tmp_path,
        monkeypatch,
        r_multiple=r_multiple,
        status_age_sec=status_age_sec,
    )

    assert "reroute_candidate" not in original.get("live_status", {})
    assert original["outcome"] == "superseded"
    assert confirmation["outcome"] == "pending"
