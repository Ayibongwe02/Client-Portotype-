"""Phase 5 — label factory.

Replays history through the existing backtest engine and writes labels in the
same schema as bootstrap_labels.jsonl. Live outcomes keep a higher weight
inside the learner (ML_LIVE_LABEL_WEIGHT); these rows are marked bootstrap.

Heavy: takes the file lock so it never runs beside forecast backfill.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = ROOT / "data" / "store" / "ml" / "factory_labels.jsonl"
CACHED_PREVIEW_OUT = ROOT / "data" / "store" / "ml" / "factory_labels_cached_preview.jsonl"

DEFAULT_PAIRS = [
    "EURUSD=X",
    "GBPUSD=X",
    "^STOXX50E",
    "^DJI",
]


def configured_pairs() -> list[str]:
    raw = os.environ.get("LABEL_FACTORY_PAIRS", "").strip() or os.environ.get("PAIRS", "").strip()
    if not raw:
        return list(DEFAULT_PAIRS)
    return [p.strip() for p in raw.split(",") if p.strip()]


def trade_to_label(trade: Any, idx: int) -> dict:
    """Map a backtest TradeRecord (or dict) onto the bootstrap label schema."""
    if hasattr(trade, "__dict__") and not isinstance(trade, dict):
        t = {
            "pair": trade.pair,
            "timeframe": trade.timeframe,
            "bar_time": trade.bar_time,
            "pattern": trade.pattern,
            "direction": trade.direction,
            "score": trade.score,
            "entry": trade.entry,
            "sl": trade.sl,
            "tp": trade.tp,
            "risk": trade.risk,
            "rr": trade.rr,
            "outcome": trade.outcome,
            "meta": trade.meta,
        }
    else:
        t = dict(trade)
    outcome = t.get("outcome")
    if outcome not in ("win", "loss"):
        return {}
    now = datetime.now(timezone.utc).isoformat()
    score = float(t.get("score") or t.get("final_score") or 0.0)
    raw_meta = t.get("meta")
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    meta.update({
        "bootstrap": True,
        "seed": "label_factory",
        "pnl_r": t.get("pnl_r"),
    })
    return {
        "id": int(idx),
        "ts": t.get("bar_time") or now,
        "pair": t.get("pair"),
        "timeframe": t.get("timeframe") or "1h",
        "bar_time": t.get("bar_time") or now,
        "pattern": t.get("pattern") or "unknown",
        "direction": int(t.get("direction") or (1 if score >= 0 else -1)),
        "raw_score": score,
        "final_score": score,
        "fired": True,
        "entry": t.get("entry"),
        "sl": t.get("sl"),
        "tp": t.get("tp"),
        "risk": t.get("risk"),
        "rr": t.get("rr") or 1.5,
        "trend": int(t.get("trend") or meta.get("trend") or 0),
        "sr_score": float(t.get("sr_score") or meta.get("sr_score") or 0.5),
        "volatility": t.get("volatility") or meta.get("volatility") or "normal",
        "outcome": outcome,
        "alerted": False,
        "meta": meta,
        "created_at": now,
    }


def labels_from_result(result, start_id: int = 1) -> list[dict]:
    rows = []
    i = start_id
    for tr in getattr(result, "trades", []) or []:
        row = trade_to_label(tr, i)
        if row:
            rows.append(row)
            i += 1
    return rows


def _one_pair(args: tuple) -> dict:
    pair, timeframe, period, min_score, *options = args
    cached_only = bool(options[0]) if options else False
    from backtest.engine import BacktestConfig, run_backtest
    from data.candles import _cache_age_sec, _STALE_CACHE_MAX_AGE_SEC, fetch_history, load_cached

    try:
        if cached_only:
            cache_age = _cache_age_sec(pair, timeframe)
            if cache_age is None or cache_age > _STALE_CACHE_MAX_AGE_SEC:
                raise RuntimeError("cached market data is missing or stale")
            candles = load_cached(pair, timeframe)
            delta = {
                "15m": pd.Timedelta(minutes=15),
                "1h": pd.Timedelta(hours=1),
                "4h": pd.Timedelta(hours=4),
                "1d": pd.Timedelta(days=1),
            }.get(timeframe)
            if delta is None:
                raise ValueError(f"Unsupported timeframe: {timeframe}")
            cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(seconds=5)
            candles = candles.loc[candles.index + delta <= cutoff]
            if candles.empty:
                raise RuntimeError("cached market data has no fully closed candles")
        else:
            # Fetch here and pass the frame to run_backtest: its public convenience
            # path falls back to synthetic candles, which must never become labels.
            candles = fetch_history(pair, timeframe, period=period)
    except Exception as exc:
        return {
            "pair": pair,
            "timeframe": timeframe,
            "n": 0,
            "labels": [],
            "error": f"{type(exc).__name__}: market data unavailable",
        }

    cfg = BacktestConfig(fired_only=True)
    result = run_backtest(pair, timeframe, df=candles, config=cfg)
    labels = [row for row in labels_from_result(result) if abs(float(row.get("final_score") or 0)) >= min_score]
    return {
        "pair": pair,
        "timeframe": timeframe,
        "n": len(labels),
        "labels": labels,
        "summary": result.summary(),
        "min_score": min_score,
    }


def run_factory(
    pairs: list[str] | None = None,
    timeframes: list[str] | None = None,
    period: str = "60d",
    out_path: Path | None = None,
    parallel: bool = True,
    min_abs_score: float = 55.0,
    cached_only: bool = False,
) -> dict[str, Any]:
    """Generate labels; cached-only mode is network-free and writes a preview."""
    from engine.ml.heavy_lock import heavy_job

    pairs = pairs or configured_pairs()
    timeframes = timeframes or ["1h"]
    jobs = [(p, tf, period, min_abs_score, cached_only) for p in pairs for tf in timeframes]
    cpu = os.cpu_count() or 2
    workers = max(1, min(cpu - 3, len(jobs))) if parallel else 1

    all_labels: list[dict] = []
    summaries = []
    with heavy_job("label_factory"):
        if workers <= 1 or len(jobs) == 1:
            for job in jobs:
                part = _one_pair(job)
                summaries.append({k: part[k] for k in ("pair", "timeframe", "n") if k in part} | ({"error": part["error"]} if part.get("error") else {}))
                all_labels.extend(part["labels"])
        else:
            # Process pool: each worker imports backtest independently.
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_one_pair, job) for job in jobs]
                for fut in as_completed(futs):
                    part = fut.result()
                    summaries.append({k: part[k] for k in ("pair", "timeframe", "n") if k in part} | ({"error": part["error"]} if part.get("error") else {}))
                    all_labels.extend(part["labels"])

    # Stable ids
    for i, row in enumerate(all_labels, start=1):
        row["id"] = i

    dest = Path(out_path or (CACHED_PREVIEW_OUT if cached_only else DEFAULT_OUT))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8") as f:
        for row in all_labels:
            f.write(json.dumps(row, default=str) + "\n")
    return {
        "ok": not any(item.get("error") for item in summaries),
        "n_labels": len(all_labels),
        "min_abs_score": min_abs_score,
        "path": str(dest),
        "workers": workers,
        "cached_only": cached_only,
        "jobs": summaries,
    }


def labels_from_frames(frames: dict[tuple[str, str], pd.DataFrame]) -> list[dict]:
    """In-process helper for tests: pair/timeframe -> OHLC frame, no network."""
    from backtest.engine import BacktestConfig, run_backtest

    rows: list[dict] = []
    cfg = BacktestConfig(fired_only=False, min_bars=30, threshold=0.0)
    for (pair, tf), df in frames.items():
        result = run_backtest(pair, tf, df=df, config=cfg)
        rows.extend(labels_from_result(result, start_id=len(rows) + 1))
    return rows
