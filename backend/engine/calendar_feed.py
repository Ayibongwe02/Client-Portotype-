"""Phase 6 — high-impact calendar. Fail-open.

Tries the widely used weekly JSON export. On any error returns
unavailable=True and an empty event list. Never raises.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "store" / "calendar_cache.json"
DEFAULT_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def _cache_read(max_age: float) -> dict | None:
    if not CACHE.exists():
        return None
    try:
        if time.time() - CACHE.stat().st_mtime > max_age:
            return None
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _normalise(raw: list) -> list[dict]:
    events = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        impact = str(item.get("impact") or item.get("Impact") or "").lower()
        if impact not in ("high", "medium", "low"):
            # some feeds use "High"
            impact = impact or "low"
        title = item.get("title") or item.get("name") or item.get("event") or ""
        currency = item.get("country") or item.get("currency") or item.get("Currency") or ""
        ts = item.get("date") or item.get("timestamp") or item.get("time") or ""
        events.append({
            "ts": str(ts),
            "currency": str(currency),
            "title": str(title),
            "impact": impact if impact in ("high", "medium", "low") else "low",
        })
    return events


def fetch_calendar(url: str | None = None, timeout: float = 4.0) -> dict[str, Any]:
    url = url or os.environ.get("CALENDAR_URL", DEFAULT_URL)
    try:
        max_age = float(os.environ.get("CALENDAR_CACHE_SEC", "3600"))
    except ValueError:
        max_age = 3600.0
    cached = _cache_read(max_age)
    if cached is not None:
        cached["cached"] = True
        return cached
    try:
        import requests

        resp = requests.get(url, timeout=timeout, headers={"User-Agent": "mayi-sentinel"})
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            data = data.get("events") or data.get("data") or []
        events = _normalise(data if isinstance(data, list) else [])
        out = {"ok": True, "unavailable": False, "events": events, "source": url}
    except Exception as e:
        out = {
            "ok": True,
            "unavailable": True,
            "events": [],
            "message": f"calendar unavailable ({e.__class__.__name__})",
        }
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(out), encoding="utf-8")
    except Exception:
        pass
    return out


def flag_near_event(pair: str, events: list[dict], window_min: int = 30) -> list[dict]:
    """Return high-impact events whose currency code appears in the pair.

    Timestamp parsing is best-effort; unparseable rows are skipped.
    """
    from datetime import datetime, timezone

    currencies = []
    # EURUSD=X -> EUR, USD ; GC=F ignored
    core = pair.replace("=X", "").replace("^", "")
    if len(core) >= 6 and core[:6].isalpha():
        currencies = [core[:3], core[3:6]]
    now = datetime.now(timezone.utc)
    hits = []
    for ev in events:
        if ev.get("impact") != "high":
            continue
        if currencies and ev.get("currency") not in currencies:
            continue
        ts = ev.get("ts") or ""
        try:
            when = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        delta_min = (when - now).total_seconds() / 60.0
        if abs(delta_min) <= window_min:
            hits.append({**ev, "minutes_away": round(delta_min, 1)})
    return hits
