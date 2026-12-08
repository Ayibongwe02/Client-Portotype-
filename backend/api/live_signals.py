"""Selection helpers for fresh, actionable signal rows."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

_TIMEFRAME_SECONDS = {"15m": 900, "1h": 3600, "4h": 14_400, "1d": 86_400}
_TERMINAL_ALERT_STATES = {"ABANDON", "MISSED", "EXPIRED", "TP_HIT", "SL_HIT"}
_PENDING_OUTCOMES = {"", "pending", "none", "open"}


def _max_age_bars() -> float:
    """How many bar-lengths a fired signal stays actionable (default 2.0).

    Was a hard-coded 1.25, which meant a signal vanished ~15 minutes into the
    next bar -- easy to miss if a scan ran a little late.
    """
    try:
        return max(1.0, float(os.environ.get("ACTIONABLE_MAX_AGE_BARS", "2.0")))
    except ValueError:
        return 2.0


def _timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def actionable_signals(
    rows: list[dict],
    alert_states: dict[str, dict] | None = None,
    *,
    now: datetime | None = None,
) -> list[dict]:
    """Return newest fresh pending fired signal per pair, excluding terminal alert states."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    states = alert_states or {}
    newest_by_pair: dict[str, dict] = {}

    for row in rows:
        outcome = str(row.get("outcome") or "pending").lower()
        if not row.get("fired") or outcome not in _PENDING_OUTCOMES:
            continue

        sid = str(row.get("id", ""))
        state = str((states.get(sid) or {}).get("state") or "").upper()
        if state in _TERMINAL_ALERT_STATES:
            continue

        bar_time = _timestamp(row.get("bar_time"))
        if bar_time is None:
            continue
        timeframe = str(row.get("timeframe") or "1h").lower()
        max_age = _TIMEFRAME_SECONDS.get(timeframe, 3600) * _max_age_bars()
        age = (now.astimezone(timezone.utc) - bar_time).total_seconds()
        if age < -60 or age > max_age:
            continue

        pair = str(row.get("pair") or "")
        if not pair:
            continue
        previous = newest_by_pair.get(pair)
        previous_time = _timestamp((previous or {}).get("bar_time"))
        if previous is None or (previous_time is not None and bar_time > previous_time):
            newest_by_pair[pair] = row

    return sorted(
        newest_by_pair.values(),
        key=lambda r: _timestamp(r.get("bar_time")) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
