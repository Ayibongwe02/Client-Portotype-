"""
Signal logger — JSONL store for every evaluated signal.

Feeds the Stage 6 dashboard. Append-only file under delivery/logs/.
Falls back to /tmp/forex_signal_logs if the project path is not writable.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_PRIMARY = Path(__file__).parent / "logs"
_FALLBACK = Path("/tmp/forex_signal_logs")

_lock = threading.RLock()
_next_id = 0
_log_path: Path | None = None
_REROUTE_STATUS_MAX_AGE_SEC = 900.0


def _resolve_log_path() -> Path:
    global _log_path
    if _log_path is not None:
        return _log_path
    for candidate in (_PRIMARY, _FALLBACK):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            test = candidate / ".write_test"
            test.write_text("ok")
            test.unlink(missing_ok=True)
            _log_path = candidate / "signals.jsonl"
            return _log_path
        except OSError:
            continue
    # last resort: in-memory only path still points somewhere
    _log_path = _FALLBACK / "signals.jsonl"
    _FALLBACK.mkdir(parents=True, exist_ok=True)
    return _log_path


def _load_all() -> list[dict[str, Any]]:
    path = _resolve_log_path()
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows


def _rewrite(rows: list[dict[str, Any]]) -> None:
    """Atomically replace signals.jsonl with a unique temp file per writer.

    API and worker processes share a bind-mounted log directory, so a fixed
    signals.tmp path lets one process overwrite or rename the other's temp.
    """
    path = _resolve_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        last_error = None
        for attempt in range(12):
            try:
                os.replace(tmp_name, path)
                last_error = None
                break
            except (PermissionError, FileNotFoundError) as exc:
                last_error = exc
                time.sleep(0.01 * (attempt + 1))
        if last_error is not None:
            raise last_error
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def init_db() -> None:
    """Ensure log directory and file exist; seed id counter."""
    global _next_id
    path = _resolve_log_path()
    rows = _load_all()
    if rows:
        _next_id = max(int(r.get("id", 0)) for r in rows) + 1
    else:
        _next_id = 1
        if not path.exists():
            path.touch()


def log_signal(
    pair: str,
    timeframe: str,
    bar_time: str | datetime,
    pattern: str,
    direction: int,
    final_score: float,
    fired: bool,
    *,
    raw_score: float | None = None,
    entry: float | None = None,
    sl: float | None = None,
    tp: float | None = None,
    risk: float | None = None,
    rr: float | None = None,
    trend: int | None = None,
    sr_score: float | None = None,
    volatility: str | None = None,
    outcome: str = "pending",
    alerted: bool = False,
    meta: dict | None = None,
    supersede_pair: bool = True,
) -> int:
    """Append one signal row. Returns the row id.

    Deduped on (pair, timeframe, bar_time): a scan re-evaluates the whole
    lookback window every cycle (auto-scan is hourly by default, replay
    windows overlap, live mode re-walks the same ~120-bar lookback), so the
    *same* historical bar gets re-detected and re-scored on every pass.
    Without this dedup, every cycle appended a brand-new row for every bar
    still inside the window — the log grew without bound, and worse: those
    duplicate rows kept the bar's original (increasingly stale) entry/sl/tp
    alive and re-surfaced as "new" in the feed, which is exactly the
    "outdated stop loss / take profit" symptom for pairs whose patterns
    fire repeatedly within a single lookback window. Now the same bar is
    updated in place instead of re-inserted, so its levels/outcome always
    reflect the most recent evaluation and it appears exactly once.
    """
    global _next_id
    init_db()
    if isinstance(bar_time, datetime):
        bar_time = bar_time.isoformat()
    bar_time = str(bar_time)
    now = datetime.now(timezone.utc).isoformat()
    path = _resolve_log_path()

    with _lock:
        rows = _load_all()
        existing = next(
            (
                r
                for r in rows
                if r.get("pair") == pair
                and r.get("timeframe") == timeframe
                and str(r.get("bar_time")) == bar_time
            ),
            None,
        )
        if existing is not None:
            sid = int(existing.get("id", 0))
            old_outcome = str(existing.get("outcome") or "").lower()
            merged_meta = dict(existing.get("meta") or {}) if isinstance(existing.get("meta"), dict) else {}
            if isinstance(meta, dict):
                for _k, _v in meta.items():
                    # A later re-scan of the same bar is a replay row with
                    # forecast=None; it must not erase a real forecast that
                    # the live scan already stored.
                    if _k == "forecast" and _v is None and merged_meta.get("forecast"):
                        continue
                    merged_meta[_k] = _v
            existing.update({
                "ts": now,
                "pattern": pattern,
                "direction": int(direction),
                "raw_score": raw_score,
                "final_score": float(final_score),
                "fired": bool(fired),
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "risk": risk,
                "rr": rr,
                "trend": trend,
                "sr_score": sr_score,
                "volatility": volatility,
                # Terminal outcomes are permanent: overlapping scan windows
                # must never reopen or relabel a completed/retired signal.
                "outcome": existing.get("outcome") if old_outcome in ("win", "loss", "superseded", "expired") else outcome,
                # Once alerted, stays alerted — don't let a re-evaluation
                # (which never re-alerts, see alert_dedup) flip it back.
                "alerted": bool(alerted) or bool(existing.get("alerted")),
                "meta": merged_meta,
                "updated_at": now,
            })
            _rewrite(rows)
            return sid

        sid = _next_id
        _next_id += 1
        row = {
            "id": sid,
            "ts": now,
            "pair": pair,
            "timeframe": timeframe,
            "bar_time": bar_time,
            "pattern": pattern,
            "direction": int(direction),
            "raw_score": raw_score,
            "final_score": float(final_score),
            "fired": bool(fired),
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "risk": risk,
            "rr": rr,
            "trend": trend,
            "sr_score": sr_score,
            "volatility": volatility,
            "outcome": outcome,
            "alerted": bool(alerted),
            "meta": meta,
            "created_at": now,
            "updated_at": now,
        }
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except OSError:
            # Project FS can be flaky in some environments — switch to /tmp
            global _log_path
            _log_path = _FALLBACK / "signals.jsonl"
            _FALLBACK.mkdir(parents=True, exist_ok=True)
            with open(_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        if supersede_pair and fired and str(outcome).lower() in ("pending", "", "none"):
            supersede_open_for_pair(pair, sid, reason="new_signal")
    return sid


def update_outcome(signal_id: int, outcome: str, auto_retrain: bool = True) -> None:
    """Set win/loss/pending on a signal. When outcome is closed and
    auto_retrain is True, triggers debounced ML retrain (fired+labeled only)."""
    now = datetime.now(timezone.utc).isoformat()
    with _lock:
        rows = _load_all()
        for r in rows:
            if int(r.get("id", -1)) == int(signal_id):
                existing_outcome = str(r.get("outcome") or "pending").lower()
                if existing_outcome in ("win", "loss", "superseded", "expired"):
                    break
                r["outcome"] = outcome
                r["updated_at"] = now
                if str(outcome).lower() in ("win", "loss", "superseded", "expired"):
                    r["closed_at"] = now
                else:
                    r.pop("closed_at", None)
                break
        _rewrite(rows)
    if auto_retrain and str(outcome).lower() in ("win", "loss"):
        try:
            from engine.ml.learner import auto_retrain as _ar
            _ar(reason=f"logger_outcome:{signal_id}:{outcome}")
        except Exception:
            pass


def _terminalize_alert_state(signal_id: int, reason: str) -> None:
    """Force the alert state machine to a terminal EXPIRED state."""
    try:
        from alert_state import force_terminal
    except ImportError:
        try:
            from engine.alert_state import force_terminal
        except ImportError:
            return
    try:
        force_terminal(signal_id, "EXPIRED", reason)
    except Exception:
        pass


def _parse_utc_datetime(value: Any) -> datetime | None:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _reroute_candidate_for(old_signal: dict, new_signal: dict, now: datetime) -> dict | None:
    if (
        not old_signal.get("fired")
        or not new_signal.get("fired")
        or old_signal.get("pair") != new_signal.get("pair")
        or old_signal.get("timeframe") != new_signal.get("timeframe")
        or int(old_signal.get("direction") or 0) != -int(new_signal.get("direction") or 0)
    ):
        return None

    new_meta = new_signal.get("meta") if isinstance(new_signal.get("meta"), dict) else {}
    if new_meta.get("live") is not True:
        return None

    old_bar = _parse_utc_datetime(old_signal.get("bar_time"))
    new_bar = _parse_utc_datetime(new_signal.get("bar_time"))
    if old_bar is None or new_bar is None or new_bar <= old_bar:
        return None

    live_status = old_signal.get("live_status")
    if not isinstance(live_status, dict):
        return None
    status_time = _parse_utc_datetime(live_status.get("ts"))
    if status_time is None or not 0 <= (now - status_time).total_seconds() <= _REROUTE_STATUS_MAX_AGE_SEC:
        return None

    existing = live_status.get("reroute_candidate")
    if isinstance(existing, dict) and existing.get("state") == "suggested":
        return existing

    mtm = live_status.get("mtm") if isinstance(live_status.get("mtm"), dict) else {}
    try:
        r_multiple = float(mtm.get("r_multiple"))
    except (TypeError, ValueError):
        return None

    from engine.ml.verdict import EXIT_R

    if r_multiple > EXIT_R:
        return None

    return {
        "state": "suggested",
        "from_direction": int(old_signal["direction"]),
        "to_direction": int(new_signal["direction"]),
        "confirmation_signal_id": int(new_signal["id"]),
        "confirmation_pattern": str(new_signal.get("pattern") or ""),
        "confirmation_bar_time": str(new_signal.get("bar_time") or ""),
        "r_multiple": round(r_multiple, 3),
        "created_at": now.isoformat(),
    }


def supersede_open_for_pair(pair: str, new_signal_id: int, reason: str = "new_signal") -> list[int]:
    """Retire every older pending fired signal for this pair."""
    now = datetime.now(timezone.utc).isoformat()
    now_dt = datetime.now(timezone.utc)
    superseded: list[int] = []
    with _lock:
        rows = _load_all()
        current = next((r for r in rows if int(r.get("id", -1)) == int(new_signal_id)), None)
        # Do not let a re-evaluation of an already-retired row retire a newer one.
        if current is None or str(current.get("outcome") or "pending").lower() not in ("pending", "", "none"):
            return superseded

        candidate_row = None
        candidate = None
        for row in rows:
            if (
                int(row.get("id", -1)) == int(new_signal_id)
                or row.get("pair") != pair
                or str(row.get("outcome") or "pending").lower() not in ("pending", "", "none", "open")
            ):
                continue
            proposed = _reroute_candidate_for(row, current, now_dt)
            if proposed is not None:
                candidate_row, candidate = row, proposed
                break

        kept_id = int(candidate_row["id"]) if candidate_row is not None else int(new_signal_id)
        if candidate_row is not None and candidate is not None:
            live_status = dict(candidate_row.get("live_status") or {})
            live_status["reroute_candidate"] = candidate
            live_status["ts"] = now
            candidate_row["live_status"] = live_status
            candidate_row["updated_at"] = now

            current_meta = dict(current.get("meta") or {}) if isinstance(current.get("meta"), dict) else {}
            current_meta["reroute_confirmation_for"] = kept_id
            current["meta"] = current_meta
            current["outcome"] = "superseded"
            current["updated_at"] = now
            current["closed_at"] = now
            current["superseded_by"] = kept_id
            superseded.append(int(new_signal_id))

        for row in rows:
            outcome = str(row.get("outcome") or "pending").lower()
            if (
                int(row.get("id", -1)) in (int(new_signal_id), kept_id)
                or row.get("pair") != pair
                or not row.get("fired")
                or outcome not in ("pending", "", "none", "open")
            ):
                continue
            sid = int(row.get("id", -1))
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            meta = dict(meta)
            meta.update({"superseded_by": kept_id, "supersede_reason": reason})
            row["meta"] = meta
            row["outcome"] = "superseded"
            row["updated_at"] = now
            row["closed_at"] = now
            row["superseded_by"] = kept_id
            superseded.append(sid)
        if superseded:
            _rewrite(rows)
    for sid in superseded:
        _terminalize_alert_state(sid, f"superseded by signal {new_signal_id}: {reason}")
    return superseded


def expire_stale_pending(max_age_days: float = 14.0) -> list[int]:
    """Expire pending fired signals older than max_age_days and terminalize them."""
    from datetime import timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    now = datetime.now(timezone.utc).isoformat()
    expired: list[int] = []
    with _lock:
        rows = _load_all()
        for row in rows:
            if not row.get("fired") or str(row.get("outcome") or "pending").lower() not in ("pending", "", "none", "open"):
                continue
            raw_ts = row.get("created_at") or row.get("bar_time") or row.get("ts")
            try:
                ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                else:
                    ts = ts.astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            if ts >= cutoff:
                continue
            sid = int(row.get("id", -1))
            row["outcome"] = "expired"
            row["updated_at"] = now
            row["closed_at"] = now
            row["expiry_reason"] = f"pending signal older than {max_age_days:g} days"
            expired.append(sid)
        if expired:
            _rewrite(rows)
    for sid in expired:
        _terminalize_alert_state(sid, f"pending signal older than {max_age_days:g} days")
    return expired


def enforce_one_active_per_pair() -> dict[str, list[int]]:
    """Migrate legacy duplicate pending threads, keeping the newest per pair."""
    expire_stale_pending()
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in _load_all():
        if not row.get("fired") or str(row.get("outcome") or "pending").lower() not in ("pending", "", "none", "open"):
            continue
        groups.setdefault(str(row.get("pair") or ""), []).append(row)
    retired: dict[str, list[int]] = {}
    for pair, rows in groups.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda r: str(r.get("created_at") or r.get("bar_time") or r.get("ts") or ""), reverse=True)
        newest_id = int(rows[0].get("id", -1))
        retired[pair] = supersede_open_for_pair(pair, newest_id, reason="one_active_pair_policy")
    return retired


def mark_alerted(signal_id: int) -> None:
    with _lock:
        rows = _load_all()
        for r in rows:
            if int(r.get("id", -1)) == int(signal_id):
                r["alerted"] = True
                break
        _rewrite(rows)


def update_second_opinion(signal_id: int, opinion: dict[str, Any]) -> bool:
    """Attach a sister-system (Sentinel) second-opinion payload to a signal row.

    Stores under key ``second_opinion``. Returns True if the signal was found.
    """
    found = False
    with _lock:
        rows = _load_all()
        for r in rows:
            if int(r.get("id", -1)) == int(signal_id):
                r["second_opinion"] = opinion
                found = True
                break
        if found:
            _rewrite(rows)
    return found


def update_live_status(signal_id: int, live_status: dict[str, Any]) -> bool:
    """Persist a live position-monitor snapshot onto a signal row.

    Written by engine.ml.monitor on every re-score of an open (pending)
    trade. Overwrites the previous ``live_status`` block in place so the
    JSONL store stays one-row-per-signal. Returns True if the signal was found.
    """
    found = False
    now = datetime.now(timezone.utc).isoformat()
    with _lock:
        rows = _load_all()
        for r in rows:
            if int(r.get("id", -1)) == int(signal_id):
                r["live_status"] = live_status
                r["updated_at"] = now
                found = True
                break
        if found:
            _rewrite(rows)
    return found


def get_signals(
    pair: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    fired_only: bool = False,
    limit: int = 500,
) -> list[dict[str, Any]]:
    init_db()
    enforce_one_active_per_pair()
    rows = _load_all()
    out: list[dict[str, Any]] = []
    for r in rows:
        if pair and r.get("pair") != pair:
            continue
        bt = str(r.get("bar_time", ""))
        if from_date and bt < from_date:
            continue
        if to_date and bt > to_date:
            continue
        if fired_only and not r.get("fired"):
            continue
        out.append(r)
    out.sort(key=lambda x: str(x.get("bar_time", "")), reverse=True)
    return out[:limit]


def stats(pair: str | None = None) -> dict[str, Any]:
    """Aggregate win rate and counts for the dashboard."""
    rows = get_signals(pair=pair, fired_only=True, limit=100_000)
    wins = sum(1 for r in rows if r.get("outcome") == "win")
    losses = sum(1 for r in rows if r.get("outcome") == "loss")
    pending = sum(1 for r in rows if r.get("outcome") == "pending")
    closed = wins + losses
    win_rate = (wins / closed * 100) if closed else 0.0
    return {
        "wins": wins,
        "losses": losses,
        "pending": pending,
        "closed": closed,
        "win_rate": round(win_rate, 1),
        "total_fired": wins + losses + pending,
    }


def get_log_path() -> Path:
    return _resolve_log_path()


# Back-compat alias used by dashboard
DB_PATH = property(lambda self: get_log_path())  # type: ignore

# module-level for simple import
def __getattr__(name: str):
    if name == "DB_PATH":
        return get_log_path()
    raise AttributeError(name)
