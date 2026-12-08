"""Historical-edge gate.

Uses the resolved outcomes already in the signal log to decide whether a
freshly-fired setup belongs to a bucket (pattern x regime x pair) that has
actually paid off. Intended to be applied to the NEWEST bar only: applying it
to historical replay bars would leak the very outcomes it is built from.

Design choices (see the review doc):
  * Edge is measured as expectancy in R, not raw win rate. With a fixed
    reward:risk of RR, breakeven win rate is 1/(1+RR) (40% at 1.5R).
  * Small buckets are shrunk toward their parent bucket
    (pair -> regime -> pattern -> overall), so a 20-trade fluke can't
    swing the gate.
  * Fail-open: if there is not enough history to judge, the signal is
    allowed and flagged "insufficient_history" rather than silently dropped.
  * Duplicate log rows for the same bar/pattern/direction (repeated scans)
    count once.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict
from typing import Any, Callable

DEFAULT_RR = 1.5
_EXCLUDED_SOURCES = {"bootstrap"}


def enabled() -> bool:
    return os.environ.get("EDGE_GATE_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def min_n() -> int:
    return int(_env_float("EDGE_GATE_MIN_N", 20))


def min_expectancy() -> float:
    return _env_float("EDGE_GATE_MIN_EXPECTANCY_R", 0.0)


def shrink_k() -> float:
    return _env_float("EDGE_GATE_SHRINK_K", 20.0)


def _regime(row: dict) -> str:
    return str((row.get("meta") or {}).get("regime") or "unknown")


def _eligible(rows: list[dict]) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for r in rows:
        if not r.get("fired") or r.get("outcome") not in ("win", "loss"):
            continue
        if str((r.get("meta") or {}).get("source") or "") in _EXCLUDED_SOURCES:
            continue
        key = (r.get("pair"), r.get("timeframe"), r.get("bar_time"), r.get("pattern"), r.get("direction"))
        seen[key] = r  # latest wins
    return list(seen.values())


def expectancy_r(win_rate: float, rr: float) -> float:
    return win_rate * rr - (1.0 - win_rate)


def build_table(rows: list[dict]) -> dict[str, Any]:
    """Return {"rr", "overall", "buckets": {key: {...}}}.

    Keys: "P:<pattern>", "PR:<pattern>|<regime>", "PRX:<pattern>|<regime>|<pair>".
    """
    elig = _eligible(rows)
    k = shrink_k()
    rrs = [float(r["rr"]) for r in elig if r.get("rr")]
    rr = sum(rrs) / len(rrs) if rrs else DEFAULT_RR

    raw: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [n, wins]
    for r in elig:
        w = 1 if r["outcome"] == "win" else 0
        pat, reg, pair = str(r.get("pattern")), _regime(r), str(r.get("pair"))
        for key in (f"P:{pat}", f"PR:{pat}|{reg}", f"PRX:{pat}|{reg}|{pair}"):
            raw[key][0] += 1
            raw[key][1] += w

    n_all = len(elig)
    wins_all = sum(1 for r in elig if r["outcome"] == "win")
    overall_wr = wins_all / n_all if n_all else 0.0

    def parent_key(key: str) -> str | None:
        kind, rest = key.split(":", 1)
        parts = rest.split("|")
        if kind == "PRX":
            return f"PR:{parts[0]}|{parts[1]}"
        if kind == "PR":
            return f"P:{parts[0]}"
        return None

    buckets: dict[str, dict] = {}

    def shrunk(key: str) -> float:
        if key in buckets:
            return buckets[key]["shrunk_win_rate"]
        n, wins = raw[key]
        pk = parent_key(key)
        prior = shrunk(pk) if pk else overall_wr
        wr = (wins + k * prior) / (n + k)
        buckets[key] = {
            "n": n, "wins": wins,
            "win_rate": wins / n if n else 0.0,
            "shrunk_win_rate": wr,
            "expectancy_r": expectancy_r(wr, rr),
        }
        return wr

    for key in sorted(raw, key=lambda s: (s.split(":", 1)[0] != "P", s.split(":", 1)[0] != "PR")):
        shrunk(key)

    return {
        "rr": rr,
        "overall": {
            "n": n_all, "wins": wins_all, "win_rate": overall_wr,
            "expectancy_r": expectancy_r(overall_wr, rr) if n_all else 0.0,
        },
        "buckets": buckets,
    }


def decide(table: dict, pattern: str, regime: str, pair: str,
           n_min: int | None = None, exp_min: float | None = None) -> dict[str, Any]:
    """Gate decision for one setup. Always returns a dict with `allow`."""
    n_min = min_n() if n_min is None else n_min
    exp_min = min_expectancy() if exp_min is None else exp_min
    buckets = table.get("buckets", {})
    regime = regime or "unknown"
    for level, key in (
        ("pattern_regime_pair", f"PRX:{pattern}|{regime}|{pair}"),
        ("pattern_regime", f"PR:{pattern}|{regime}"),
        ("pattern", f"P:{pattern}"),
    ):
        b = buckets.get(key)
        if b and b["n"] >= n_min:
            allow = b["expectancy_r"] >= exp_min
            return {
                "allow": allow, "level": level, "n": b["n"],
                "win_rate": round(b["win_rate"], 3),
                "shrunk_win_rate": round(b["shrunk_win_rate"], 3),
                "expectancy_r": round(b["expectancy_r"], 3),
                "reason": "ok" if allow else "gated: low historical edge",
            }
    return {
        "allow": True, "level": "none", "n": 0, "win_rate": None,
        "shrunk_win_rate": None, "expectancy_r": None,
        "reason": "insufficient_history",
    }


_cache: dict[str, Any] = {"ts": 0.0, "table": None}


def get_table(loader: Callable[[], list[dict]], ttl: float = 60.0) -> dict[str, Any]:
    now = time.time()
    if _cache["table"] is None or now - _cache["ts"] > ttl:
        _cache["table"] = build_table(loader())
        _cache["ts"] = now
    return _cache["table"]


def reset_cache() -> None:
    _cache["ts"], _cache["table"] = 0.0, None
