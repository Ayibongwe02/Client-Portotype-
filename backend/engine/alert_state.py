"""
Signal state machine and fast monitor for Ma-yi Sentinel (Phase 2).

States:
  WATCHING, GET_READY, ENTER, ACTIVE, WEAKENING, ABANDON,
  MISSED, EXPIRED, TP_HIT, SL_HIT

Distances measured in ATR units. Events written as JSON lines to
delivery/logs/alerts.jsonl. Per-signal state persisted atomically to
delivery/logs/signal_states.json.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
ALERTS_LOG = ROOT / "delivery" / "logs" / "alerts.jsonl"
STATES_PATH = ROOT / "delivery" / "logs" / "signal_states.json"
HEARTBEAT_PATH = ROOT / "data" / "store" / "worker.heartbeat"

# Defaults from handover (all overridable via env)
def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


ALERT_TICK_SEC = _env_float("ALERT_TICK_SEC", 15.0)
ALERT_ARM_ATR = _env_float("ALERT_ARM_ATR", 0.75)
ALERT_REARM_ATR = _env_float("ALERT_REARM_ATR", 1.0)
ALERT_ENTER_CHASE_ATR = _env_float("ALERT_ENTER_CHASE_ATR", 0.25)
ALERT_FEED_MAX_AGE_SEC = _env_float("ALERT_FEED_MAX_AGE_SEC", 120.0)
ALERT_WEAKEN_SCORE_DROP = _env_float("ALERT_WEAKEN_SCORE_DROP", 15.0)
ALERT_COOLDOWN_SEC = _env_float("ALERT_COOLDOWN_SEC", 300.0)

VALID_STATES = frozenset({
    "WATCHING", "GET_READY", "ENTER", "ACTIVE", "WEAKENING", "ABANDON",
    "MISSED", "EXPIRED", "TP_HIT", "SL_HIT",
})

TERMINAL = frozenset({"MISSED", "EXPIRED", "TP_HIT", "SL_HIT", "ABANDON"})

# Allowed transitions (from -> set of to)
ALLOWED = {
    "WATCHING": {"GET_READY", "ENTER", "MISSED", "EXPIRED"},
    "GET_READY": {"WATCHING", "ENTER", "MISSED", "EXPIRED"},
    "ENTER": {"ACTIVE", "MISSED"},
    "ACTIVE": {"WEAKENING", "ABANDON", "TP_HIT", "SL_HIT"},
    "WEAKENING": {"ACTIVE", "ABANDON", "TP_HIT", "SL_HIT"},
    "ABANDON": set(),
    "MISSED": set(),
    "EXPIRED": set(),
    "TP_HIT": set(),
    "SL_HIT": set(),
}

_lock = threading.Lock()
_states: dict[str, dict[str, Any]] = {}
_last_event_ts: dict[str, float] = {}  # signal_id -> monotonic for cooldown


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def load_states() -> dict[str, dict[str, Any]]:
    global _states
    with _lock:
        if STATES_PATH.exists():
            try:
                with open(STATES_PATH, encoding="utf-8") as f:
                    _states = json.load(f)
            except Exception:
                _states = {}
        return dict(_states)


def save_states() -> None:
    with _lock:
        _atomic_write(STATES_PATH, _states)


def touch_heartbeat() -> None:
    HEARTBEAT_PATH.parent.mkdir(parents=True, exist_ok=True)
    HEARTBEAT_PATH.write_text(_now_iso(), encoding="utf-8")


def get_heartbeat_age_sec() -> Optional[float]:
    if not HEARTBEAT_PATH.exists():
        return None
    try:
        mtime = HEARTBEAT_PATH.stat().st_mtime
        return max(0.0, time.time() - mtime)
    except Exception:
        return None


def append_event(event: dict[str, Any]) -> None:
    ALERTS_LOG.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, default=str) + "\n"
    with open(ALERTS_LOG, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()


def _cooldown_ok(signal_id: str, state: str) -> bool:
    key = f"{signal_id}:{state}"
    now = time.monotonic()
    last = _last_event_ts.get(key)
    # `None` = never alerted. (Defaulting to 0.0 compared against
    # time.monotonic() silenced the first alert on any freshly booted host.)
    if last is not None and now - last < ALERT_COOLDOWN_SEC:
        return False
    _last_event_ts[key] = now
    return True


def dist_atr(price: float, level: float, atr: float, direction: int) -> float:
    """Signed distance in ATR: positive means price is on the correct side of level for approach."""
    if atr <= 0:
        return 0.0
    # For long: entry is above current price typically; dist = (entry - price) / atr
    # For short: (price - entry) / atr
    if direction > 0:
        return (level - price) / atr
    return (price - level) / atr


def evaluate_signal(
    signal: dict[str, Any],
    price: float,
    atr: float,
    feed_age_sec: float,
    score: Optional[float] = None,
    prev_score: Optional[float] = None,
    structure_broken: bool = False,
    opposite_pattern: bool = False,
    ht_bias_flipped: bool = False,
    ml_win_prob: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """
    Evaluate one signal against current price. Returns an event dict if state
    changed and an alert should be emitted, else None.
    Mutates persisted state.
    """
    sid = str(signal.get("id") or signal.get("signal_id") or "")
    if not sid:
        return None

    pair = signal.get("pair") or signal.get("symbol") or ""
    timeframe = signal.get("timeframe") or "1h"
    direction = int(signal.get("direction") or 1)
    entry = float(signal.get("entry") or 0)
    stop = float(signal.get("stop") or signal.get("sl") or 0)
    target = float(signal.get("target") or signal.get("tp") or 0)

    with _lock:
        st = _states.get(sid)
        if st is None:
            st = {
                "state": "WATCHING",
                "prev_state": None,
                "entered_at": None,
                "last_price": None,
                "armed_once": False,
                "updated_at": _now_iso(),
            }
            _states[sid] = st

        current = st["state"]
        if current in TERMINAL:
            return None

        # Stale feed: suppress actionable alerts
        if feed_age_sec > ALERT_FEED_MAX_AGE_SEC:
            if current in ("GET_READY", "ENTER", "ACTIVE", "WEAKENING"):
                # emit one status event only if not already noted
                if not st.get("feed_stale_noted"):
                    st["feed_stale_noted"] = True
                    event = _make_event(
                        sid, pair, timeframe, direction, "WATCHING", current,
                        None, price, entry, stop, target, atr, feed_age_sec,
                        reason="feed stale; alerts suppressed",
                    )
                    st["state"] = "WATCHING"
                    st["prev_state"] = current
                    st["updated_at"] = _now_iso()
                    return event
            return None
        else:
            st["feed_stale_noted"] = False

        new_state = current
        reason = ""
        sound = None

        d_entry = dist_atr(price, entry, atr, direction)
        # Absolute distance to entry (how far)
        abs_dist = abs(d_entry)

        if current == "WATCHING":
            # Approaching from the correct side: for long, price below entry and rising toward it
            if abs_dist <= ALERT_ARM_ATR and d_entry >= 0:
                # on the approach side or at entry
                new_state = "GET_READY"
                reason = f"within {ALERT_ARM_ATR} ATR of entry"
                sound = "ready"
            elif abs_dist <= ALERT_ENTER_CHASE_ATR and d_entry < 0:
                # already past entry within chase
                new_state = "ENTER"
                reason = "entry crossed (gap/fast move)"
                sound = "enter"
            elif d_entry < -ALERT_ENTER_CHASE_ATR:
                new_state = "MISSED"
                reason = "price ran past chase limit without trigger"

        elif current == "GET_READY":
            if abs_dist > ALERT_REARM_ATR and d_entry > 0:
                # retreated
                new_state = "WATCHING"
                reason = "price moved beyond re-arm distance"
            elif d_entry <= 0 and abs_dist <= ALERT_ENTER_CHASE_ATR:
                new_state = "ENTER"
                reason = "entry level crossed"
                sound = "enter"
            elif d_entry < -ALERT_ENTER_CHASE_ATR:
                new_state = "MISSED"
                reason = "price ran past chase limit"

        elif current == "ENTER":
            # Immediately transition to ACTIVE after emitting ENTER
            new_state = "ACTIVE"
            reason = "triggered; thesis intact"
            st["entered_at"] = _now_iso()
            st["armed_once"] = True

        elif current in ("ACTIVE", "WEAKENING"):
            # Check terminal outcomes first
            if direction > 0:
                if price <= stop:
                    new_state = "SL_HIT"
                    sound = "sl"
                    reason = "stop loss hit"
                elif price >= target:
                    new_state = "TP_HIT"
                    sound = "tp"
                    reason = "take profit hit"
            else:
                if price >= stop:
                    new_state = "SL_HIT"
                    sound = "sl"
                    reason = "stop loss hit"
                elif price <= target:
                    new_state = "TP_HIT"
                    sound = "tp"
                    reason = "take profit hit"

            if new_state == current:
                # ABANDON conditions
                abandon = False
                weaken = False
                if ht_bias_flipped and (score is not None and score < 50):
                    abandon = True
                    reason = "higher-TF bias flipped and score under floor"
                if opposite_pattern:
                    abandon = True
                    reason = "opposite-direction pattern formed"
                if structure_broken:
                    abandon = True
                    reason = "structure level broken before stop"
                if ml_win_prob is not None and ml_win_prob < 0.35:
                    abandon = True
                    reason = "ML win probability under threshold"

                if score is not None and prev_score is not None:
                    drop = prev_score - score
                    if drop >= ALERT_WEAKEN_SCORE_DROP:
                        weaken = True
                        if not reason:
                            reason = f"score dropped {drop:.0f} points"

                # half distance to stop retraced
                if current == "ACTIVE" and stop and entry:
                    risk = abs(entry - stop)
                    if risk > 0:
                        retrace = abs(price - entry) / risk
                        if retrace >= 0.5 and (
                            (direction > 0 and price < entry) or (direction < 0 and price > entry)
                        ):
                            weaken = True
                            if not reason:
                                reason = "half risk retraced"

                if abandon:
                    new_state = "ABANDON"
                    sound = "abandon"
                elif weaken and current == "ACTIVE":
                    new_state = "WEAKENING"
                    # visual only by default
                elif not weaken and current == "WEAKENING":
                    new_state = "ACTIVE"
                    reason = "thesis recovered"

        if new_state == current:
            st["last_price"] = price
            st["updated_at"] = _now_iso()
            return None

        # Transition
        if new_state not in ALLOWED.get(current, set()) and new_state != current:
            # Allow ENTER from WATCHING (documented exception)
            if not (current == "WATCHING" and new_state == "ENTER"):
                # force through GET_READY if required? Document says emit GET_READY first unless stale
                if current == "WATCHING" and new_state == "ENTER":
                    # emit GET_READY then ENTER in sequence? For simplicity emit ENTER with note
                    pass

        if sound and not _cooldown_ok(sid, new_state):
            sound = None  # still change state, suppress duplicate sound

        prev = current
        st["prev_state"] = prev
        st["state"] = new_state
        st["last_price"] = price
        st["updated_at"] = _now_iso()
        if new_state == "ENTER":
            st["entered_at"] = _now_iso()

        event = _make_event(
            sid, pair, timeframe, direction, new_state, prev,
            sound, price, entry, stop, target, atr, feed_age_sec, reason,
        )
        return event


def _make_event(
    signal_id: str,
    pair: str,
    timeframe: str,
    direction: int,
    state: str,
    prev_state: Optional[str],
    sound: Optional[str],
    price: float,
    entry: float,
    stop: float,
    target: float,
    atr: float,
    feed_age_sec: float,
    reason: str,
) -> dict[str, Any]:
    dir_str = "long" if direction > 0 else "short"
    dist = dist_atr(price, entry, atr, direction) if atr > 0 else 0.0
    return {
        "id": str(uuid.uuid4()),
        "ts": _now_iso(),
        "signal_id": int(signal_id) if str(signal_id).isdigit() else signal_id,
        "pair": pair,
        "timeframe": timeframe,
        "direction": dir_str,
        "state": state,
        "prev_state": prev_state,
        "sound": sound,
        "price": round(price, 5),
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "target": round(target, 5),
        "atr": round(atr, 6),
        "dist_atr": round(dist, 3),
        "reason": reason,
        "feed_age_sec": round(feed_age_sec, 1),
    }


def force_terminal(signal_id: int | str, state: str, reason: str = "") -> bool:
    """Persist a terminal state even when the normal transition path is unavailable."""
    terminal = str(state).upper()
    if terminal not in TERMINAL:
        raise ValueError(f"state must be terminal, got {state!r}")
    sid = str(signal_id)
    now = _now_iso()
    with _lock:
        if STATES_PATH.exists():
            try:
                with open(STATES_PATH, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    _states.update(loaded)
            except Exception:
                pass
        st = _states.setdefault(sid, {})
        if st.get("state") in TERMINAL:
            return False
        previous = st.get("state")
        st.update({
            "state": terminal,
            "prev_state": previous,
            "terminal_reason": reason,
            "updated_at": now,
        })
        _atomic_write(STATES_PATH, _states)
    return True


def get_all_states() -> dict[str, dict[str, Any]]:
    with _lock:
        return {k: dict(v) for k, v in _states.items()}


def get_alerts_since(since_ts: Optional[str] = None, limit: int = 200) -> list[dict]:
    if not ALERTS_LOG.exists():
        return []
    out = []
    with open(ALERTS_LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if since_ts and ev.get("ts", "") < since_ts:
                continue
            out.append(ev)
    return out[-limit:]
