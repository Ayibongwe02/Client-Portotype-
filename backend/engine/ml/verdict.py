"""Trade verdicts for the live monitor.

Turns the numbers the monitor already computes (ML win probability, R-multiple,
noise read, conviction trend, progress to TP/SL) into one plain label the desk
and Telegram can show:

    ACT_NOW       win probability above 50% and the trade is healthy
    RUNNING       healthy, but already well on its way to target - don't chase
    WATCH         win probability at/below 50%, nothing wrong yet - keep watching
    CAUTION       something is going wrong - be careful
    EXIT_WARNING  this looks like a bad trade - consider getting out
    SCORING       no win probability yet
    CLOSED        trade already hit TP or SL

``compute_verdict`` is a pure function (no I/O) so it is cheap to unit-test.
``notify_verdict_change`` writes the alert event + Telegram message when a
trade moves into ACT_NOW / CAUTION / EXIT_WARNING.

All thresholds are env-tunable.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any, Optional


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


# --- thresholds (override via env) -----------------------------------------
# 0.50 passed ~65% of setups (the labels' base win rate is already ~55%, and
# break-even at 1.5R is only 40%), so it filtered almost nothing. Out-of-sample
# walk-forward shows win rate rising monotonically with model probability:
# >=0.58 keeps ~38% of setups at ~62% wins, >=0.60 keeps ~32% at ~64%.
ACT_NOW_PROB = _f("VERDICT_ACT_NOW_PROB", 0.58)        # win prob must be ABOVE this
ACT_NOW_HYSTERESIS = _f("VERDICT_ACT_NOW_HYST", 0.03)  # stay ACT_NOW until prob < this much below
BAD_PROB = _f("VERDICT_BAD_PROB", 0.40)                # model clearly doubts the trade
CAUTION_R = _f("VERDICT_CAUTION_R", -0.50)             # losing this much of planned risk
EXIT_R = _f("VERDICT_EXIT_R", -0.80)                   # almost at the stop
PROB_DROP = _f("VERDICT_PROB_DROP", 0.10)              # win prob fell this much since first reading
RUNNING_TP_PROGRESS = _f("VERDICT_RUNNING_TP", 0.50)   # this far to target = already running
ALERT_COOLDOWN_SEC = _f("VERDICT_ALERT_COOLDOWN_SEC", 1800.0)

LABELS = {
    "ACT_NOW": "FIRED · ACT NOW",
    "RUNNING": "WORKING · DON'T CHASE",
    "WATCH": "WATCH",
    "CAUTION": "CAUTION",
    "EXIT_WARNING": "BAD TRADE · CONSIDER EXIT",
    "REROUTE_CANDIDATE": "REROUTE SUGGESTED · REVIEW",
    "SCORING": "SCORING…",
    "CLOSED": "CLOSED",
}
# green / blue / grey / amber / red — the UI maps these to colours
LEVELS = {
    "ACT_NOW": "go",
    "RUNNING": "info",
    "WATCH": "neutral",
    "CAUTION": "warn",
    "EXIT_WARNING": "danger",
    "REROUTE_CANDIDATE": "warn",
    "SCORING": "neutral",
    "CLOSED": "neutral",
}
# higher = shown first on the Monitor page
PRIORITY = {
    "EXIT_WARNING": 6,
    "CAUTION": 5,
    "ACT_NOW": 4,
    "RUNNING": 3,
    "WATCH": 2,
    "SCORING": 1,
    "CLOSED": 0,
    "REROUTE_CANDIDATE": 7,
}
ALERTABLE = frozenset({"ACT_NOW", "CAUTION", "EXIT_WARNING", "REROUTE_CANDIDATE"})


def _num(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _pct(p: float) -> str:
    return f"{p * 100:.0f}%"


def compute_verdict(
    live_status: Optional[dict],
    *,
    outcome: Optional[str] = None,
    fallback_prob: Optional[float] = None,
    prev_verdict: Optional[str] = None,
) -> dict[str, Any]:
    """Return {verdict, label, level, reasons, prob_win, priority}.

    live_status   the monitor's live_status block (may be None / partial)
    fallback_prob entry-time ML probability, used when no live reading exists
    prev_verdict  last verdict for this trade (adds hysteresis so ACT_NOW does
                  not flicker on/off around 50%)
    """
    ls = live_status if isinstance(live_status, dict) else {}
    oc = str(outcome or ls.get("outcome") or "").lower()

    def out(verdict: str, reasons: list[str], prob: Optional[float]) -> dict[str, Any]:
        return {
            "verdict": verdict,
            "label": LABELS[verdict],
            "level": LEVELS[verdict],
            "priority": PRIORITY[verdict],
            "reasons": reasons,
            "prob_win": prob,
        }

    if oc in ("win", "loss") or ls.get("closed"):
        word = "hit take-profit" if oc == "win" else "hit stop-loss" if oc == "loss" else "closed"
        return out("CLOSED", [f"Trade {word}."], _num(ls.get("prob_win")))

    reroute = ls.get("reroute_candidate")
    if isinstance(reroute, dict) and reroute.get("state") == "suggested":
        side = "long" if _num(reroute.get("to_direction")) == 1 else "short"
        r_at_trigger = _num(reroute.get("r_multiple"))
        detail = f" at {r_at_trigger:.2f}R" if r_at_trigger is not None else ""
        return out(
            "REROUTE_CANDIDATE",
            [
                f"A newer closed-bar signal suggests reviewing a switch to {side}{detail}. "
                "Advisory only: the existing trade direction and stop have not changed."
            ],
            _num(ls.get("prob_win")),
        )

    prob = _num(ls.get("prob_win"))
    if prob is None:
        prob = _num(fallback_prob)
    if prob is None:
        return out("SCORING", ["No win probability yet — waiting for the next re-score."], None)

    mtm = ls.get("mtm") if isinstance(ls.get("mtm"), dict) else {}
    noise = ls.get("noise") if isinstance(ls.get("noise"), dict) else {}
    r = _num(mtm.get("r_multiple"))
    prog_tp = _num(mtm.get("progress_tp")) or 0.0
    noise_state = str(noise.get("state") or "").lower()
    conviction = str(ls.get("conviction") or "").lower()

    # How far has the win probability fallen since this trade was first scored?
    hist = ls.get("prob_history") if isinstance(ls.get("prob_history"), list) else []
    first = _num(hist[0].get("prob_win")) if hist and isinstance(hist[0], dict) else None
    drop = (first - prob) if first is not None else 0.0

    # ---- danger: this looks like a bad trade ------------------------------
    exit_reasons: list[str] = []
    if r is not None and r <= EXIT_R:
        exit_reasons.append(f"Price is {abs(r):.1f}R against you — close to your stop-loss.")
    if prob < BAD_PROB and r is not None and r < 0:
        exit_reasons.append(f"Win probability only {_pct(prob)} and the trade is losing.")
    if noise_state == "adverse" and conviction == "falling" and prob <= ACT_NOW_PROB:
        exit_reasons.append(f"Price moving against you, confidence falling ({_pct(prob)}).")
    if exit_reasons:
        return out("EXIT_WARNING", exit_reasons, prob)

    # ---- caution: something is going wrong --------------------------------
    caution: list[str] = []
    if r is not None and r <= CAUTION_R:
        caution.append(f"Trade is {abs(r):.1f}R against you.")
    if noise_state == "adverse":
        caution.append("Price has moved beyond normal noise against the trade.")
    if prob < BAD_PROB:
        caution.append(f"Model doubts this trade: win probability {_pct(prob)}.")
    if drop >= PROB_DROP and first is not None:
        caution.append(f"Win probability fell from {_pct(first)} to {_pct(prob)} since entry.")
    if conviction == "falling" and prob <= ACT_NOW_PROB + 0.05:
        caution.append("Confidence is falling.")
    if caution:
        if prob > ACT_NOW_PROB:
            caution.append(f"Win probability is still {_pct(prob)}, so don't panic — but be careful.")
        return out("CAUTION", caution, prob)

    # ---- healthy -----------------------------------------------------------
    threshold = ACT_NOW_PROB - (ACT_NOW_HYSTERESIS if prev_verdict == "ACT_NOW" else 0.0)
    if prob > threshold:
        if prog_tp >= RUNNING_TP_PROGRESS:
            return out(
                "RUNNING",
                [f"Win probability {_pct(prob)} and already {prog_tp * 100:.0f}% of the way to target — don't chase; manage the stop."],
                prob,
            )
        reasons = [f"Win probability {_pct(prob)} (above {_pct(ACT_NOW_PROB)})."]
        if r is not None and r > 0:
            reasons.append(f"Trade is {r:.1f}R in profit.")
        if conviction == "rising":
            reasons.append("Confidence is rising.")
        return out("ACT_NOW", reasons, prob)

    return out("WATCH", [f"Win probability {_pct(prob)} — not above {_pct(ACT_NOW_PROB)} yet. Keep watching."], prob)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

_SOUND = {
    "ACT_NOW": "enter",
    "CAUTION": "abandon",
    "EXIT_WARNING": "abandon",
    "REROUTE_CANDIDATE": "abandon",
}
_EMOJI = {"ACT_NOW": "🔥", "CAUTION": "⚠️", "EXIT_WARNING": "🛑", "REROUTE_CANDIDATE": "🔄"}


def format_verdict_message(event: dict) -> str:
    pair = str(event.get("pair") or "").replace("=X", "").replace("^", "")
    side = str(event.get("direction") or "").upper()
    state = str(event.get("state") or "")
    prob = _num(event.get("prob_win"))
    lines = [
        f"{_EMOJI.get(state, '📢')} *{LABELS.get(state, state)}* — `{pair}` {side} ({event.get('timeframe', '')})",
    ]
    if prob is not None:
        lines.append(f"Win probability: *{_pct(prob)}*")
    if event.get("reason"):
        lines.append(str(event["reason"]))
    lines.append(
        f"Price `{event.get('price')}`  Entry `{event.get('entry')}`  "
        f"Stop `{event.get('stop')}`  Target `{event.get('target')}`"
    )
    return "\n".join(lines)


def notify_verdict_change(
    signal: dict,
    status: dict,
    verdict: dict,
    prev_verdict: Optional[str],
) -> Optional[dict]:
    """Emit an alert (alerts.jsonl + Telegram) if this verdict is new and actionable.

    Mutates ``status['verdict_alerted']`` (verdict -> epoch seconds) so the same
    verdict cannot re-alert within ALERT_COOLDOWN_SEC. Returns the event or None.
    Never raises — a failed notification must not break monitoring.
    """
    try:
        if os.environ.get("MONITOR_VERDICT_ALERTS", "true").strip().lower() not in ("1", "true", "yes", "on"):
            return None
        v = verdict["verdict"]
        if v not in ALERTABLE or v == prev_verdict:
            return None

        import time as _t

        alerted = dict(status.get("verdict_alerted") or {})
        last = _num(alerted.get(v))
        now = _t.time()
        if last is not None and now - last < ALERT_COOLDOWN_SEC:
            return None
        alerted[v] = now
        status["verdict_alerted"] = alerted

        direction = int(signal.get("direction") or 0)
        event = {
            "id": str(uuid.uuid4()),
            "ts": datetime.now(timezone.utc).isoformat(),
            "signal_id": signal.get("id"),
            "pair": signal.get("pair"),
            "timeframe": signal.get("timeframe"),
            "direction": "long" if direction > 0 else "short",
            "state": v,
            "prev_state": prev_verdict,
            "sound": _SOUND.get(v),
            "price": status.get("current_price"),
            "entry": signal.get("entry"),
            "stop": signal.get("sl"),
            "target": signal.get("tp"),
            "prob_win": verdict.get("prob_win"),
            "reason": " ".join(verdict.get("reasons") or []),
            "source": "monitor_verdict",
        }
        try:
            from engine.alert_state import append_event
        except ImportError:  # pragma: no cover
            from alert_state import append_event  # type: ignore
        append_event(event)

        try:
            try:
                from delivery.alerts import send_telegram
            except ImportError:  # pragma: no cover
                from alerts import send_telegram  # type: ignore
            send_telegram(format_verdict_message(event))
        except Exception:
            pass
        return event
    except Exception:
        return None
