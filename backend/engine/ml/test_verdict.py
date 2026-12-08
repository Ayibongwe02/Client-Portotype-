"""Tests for monitor verdicts (ACT NOW / CAUTION / BAD TRADE)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.ml import verdict as V
from engine.ml.verdict import compute_verdict


def ls(prob, r=0.0, noise="noise", conv="flat", prog_tp=0.0, hist=None):
    return {
        "prob_win": prob,
        "conviction": conv,
        "mtm": {"r_multiple": r, "progress_tp": prog_tp, "progress_sl": max(0.0, -r)},
        "noise": {"state": noise},
        "prob_history": [{"prob_win": h} for h in (hist or [])],
    }


def test_above_50_healthy_is_act_now():
    v = compute_verdict(ls(0.62, r=0.1, noise="favorable"))
    assert v["verdict"] == "ACT_NOW"
    assert "FIRED" in v["label"] and "ACT NOW" in v["label"]


def test_exactly_50_is_not_act_now():
    assert compute_verdict(ls(0.50))["verdict"] == "WATCH"


def test_below_50_healthy_is_watch():
    assert compute_verdict(ls(0.434, r=0.13, noise="favorable"))["verdict"] == "WATCH"


def test_high_prob_but_going_negative_is_caution():
    # real trade 2053: 66% win prob but -0.5R and adverse
    v = compute_verdict(ls(0.663, r=-0.515, noise="adverse"))
    assert v["verdict"] == "CAUTION"
    assert any("still 66%" in x for x in v["reasons"])


def test_close_to_stop_is_exit_warning():
    assert compute_verdict(ls(0.7, r=-0.9, noise="adverse"))["verdict"] == "EXIT_WARNING"


def test_low_prob_and_losing_is_exit_warning():
    assert compute_verdict(ls(0.35, r=-0.2))["verdict"] == "EXIT_WARNING"


def test_low_prob_but_in_profit_is_only_caution():
    assert compute_verdict(ls(0.388, r=0.3, noise="favorable"))["verdict"] == "CAUTION"


def test_prob_drop_since_entry_is_caution():
    v = compute_verdict(ls(0.55, r=0.0, hist=[0.70, 0.62, 0.55]))
    assert v["verdict"] == "CAUTION"


def test_adverse_and_falling_and_weak_is_exit_warning():
    assert compute_verdict(ls(0.48, r=-0.3, noise="adverse", conv="falling"))["verdict"] == "EXIT_WARNING"


def test_well_on_its_way_is_running_not_act_now():
    assert compute_verdict(ls(0.7, r=0.9, noise="favorable", prog_tp=0.6))["verdict"] == "RUNNING"


def test_hysteresis_keeps_act_now_just_under_threshold():
    from engine.ml.verdict import ACT_NOW_PROB, ACT_NOW_HYSTERESIS
    just_under = ACT_NOW_PROB - 0.02
    well_under = ACT_NOW_PROB - ACT_NOW_HYSTERESIS - 0.04
    assert compute_verdict(ls(just_under))["verdict"] == "WATCH"
    assert compute_verdict(ls(just_under), prev_verdict="ACT_NOW")["verdict"] == "ACT_NOW"
    assert compute_verdict(ls(well_under), prev_verdict="ACT_NOW")["verdict"] == "WATCH"


def test_no_prob_is_scoring_and_fallback_used():
    assert compute_verdict(None)["verdict"] == "SCORING"
    assert compute_verdict(None, fallback_prob=0.7)["verdict"] == "ACT_NOW"


def test_closed_trade():
    assert compute_verdict(ls(0.9), outcome="win")["verdict"] == "CLOSED"
    assert compute_verdict(ls(0.9), outcome="loss")["verdict"] == "CLOSED"


def test_reroute_candidate_precedes_probability_verdicts():
    v = compute_verdict({
        "prob_win": 0.7,
        "reroute_candidate": {"state": "suggested", "to_direction": -1, "r_multiple": -0.8},
    })

    assert v["verdict"] == "REROUTE_CANDIDATE"
    assert "switch to short" in v["reasons"][0]
    assert "Advisory only" in v["reasons"][0]


def test_notify_dedups_and_only_alerts_actionable(monkeypatch, tmp_path):
    import engine.alert_state as A
    monkeypatch.setattr(A, "ALERTS_LOG", tmp_path / "alerts.jsonl")
    monkeypatch.setattr("delivery.alerts.send_telegram", lambda *_a, **_k: True)
    sig = {"id": 7, "pair": "EURUSD=X", "timeframe": "1h", "direction": 1, "entry": 1.1, "sl": 1.09, "tp": 1.12}
    status = {"current_price": 1.101}
    act = compute_verdict(ls(0.7))
    ev = V.notify_verdict_change(sig, status, act, None)
    assert ev and ev["state"] == "ACT_NOW" and ev["direction"] == "long"
    # same verdict again -> no duplicate
    assert V.notify_verdict_change(sig, status, act, "ACT_NOW") is None
    # re-entering ACT_NOW inside cooldown -> suppressed
    assert V.notify_verdict_change(sig, status, act, "WATCH") is None
    # WATCH never alerts
    assert V.notify_verdict_change(sig, {}, compute_verdict(ls(0.45)), "ACT_NOW") is None
    # CAUTION alerts
    ev2 = V.notify_verdict_change(sig, status, compute_verdict(ls(0.7, r=-0.6)), "ACT_NOW")
    assert ev2 and ev2["state"] == "CAUTION"
    assert (tmp_path / "alerts.jsonl").read_text().count("\n") == 2
