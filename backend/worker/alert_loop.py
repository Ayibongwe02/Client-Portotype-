"""
Fast alert monitor loop (Phase 2). Runs only in ROLE=worker or ROLE=all
when WORKER_HEAVY is not forcing it off.

Ticks every ALERT_TICK_SEC, fetches latest prices for armed/open signals,
runs the state machine, appends events to alerts.jsonl, touches heartbeat.
"""
from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent

# Ensure imports work
import sys
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "delivery"))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "engine"))

from engine.alert_state import (
    ALERT_TICK_SEC,
    evaluate_signal,
    load_states,
    save_states,
    append_event,
    touch_heartbeat,
    get_all_states,
)


def _price_feed_mode() -> str:
    return os.environ.get("PRICE_FEED", "live").strip().lower()


def _fetch_prices_batch(pairs: list[str]) -> dict[str, tuple[float, float]]:
    """
    Return {pair: (price, age_sec)}.
    Prefer OANDA / Twelve Data if keys present; else yfinance.
    Cache ~10s internally via simple module-level cache.
    """
    import time as _t
    now = _t.time()
    cache = getattr(_fetch_prices_batch, "_cache", {})
    cache_ts = getattr(_fetch_prices_batch, "_cache_ts", 0.0)
    if now - cache_ts < 10.0 and all(p in cache for p in pairs):
        return {p: cache[p] for p in pairs}

    result: dict[str, tuple[float, float]] = {}
    mode = _price_feed_mode()

    if mode == "sim":
        # Simulator: prices driven by external script or simple ramp; leave as-is
        for p in pairs:
            result[p] = cache.get(p, (1.0, 0.0))
        return result

    # Try yfinance as baseline (always available)
    try:
        import yfinance as yf
        for p in pairs:
            try:
                t = yf.Ticker(p)
                hist = t.history(period="1d", interval="1m")
                if hist is not None and not hist.empty:
                    price = float(hist["Close"].iloc[-1])
                    # approximate age from last bar
                    last_ts = hist.index[-1]
                    if hasattr(last_ts, "timestamp"):
                        age = max(0.0, now - last_ts.timestamp())
                    else:
                        age = 30.0
                    result[p] = (price, age)
                else:
                    result[p] = cache.get(p, (0.0, 999.0))
            except Exception:
                result[p] = cache.get(p, (0.0, 999.0))
    except Exception:
        for p in pairs:
            result[p] = cache.get(p, (0.0, 999.0))

    _fetch_prices_batch._cache = result  # type: ignore
    _fetch_prices_batch._cache_ts = now  # type: ignore
    return result


def _load_open_signals() -> list[dict[str, Any]]:
    """Load pending / open signals from the logger DB or signals.jsonl."""
    try:
        from logger import get_signals
        rows = get_signals(limit=200)
        out = []
        for r in rows:
            # pending or open-ish
            outcome = (r.get("outcome") or "").lower()
            if outcome in ("", "pending", "none", "open"):
                out.append(r)
        return out
    except Exception:
        pass
    # Fallback: parse signals.jsonl
    path = ROOT / "delivery" / "logs" / "signals.jsonl"
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                import json
                s = json.loads(line)
                if (s.get("outcome") or "pending").lower() in ("", "pending", "none", "open"):
                    out.append(s)
            except Exception:
                continue
    return out[-100:]


def _get_atr_for_signal(signal: dict) -> float:
    """Best-effort ATR(14) for the signal's pair/timeframe."""
    try:
        from data.candles import load_candles
        from engine.context import compute_atr
        pair = signal.get("pair") or signal.get("symbol")
        tf = signal.get("timeframe") or "1h"
        df = load_candles(pair, tf, period="5d")
        if df is not None and len(df) > 20:
            atr = compute_atr(df, 14)
            val = float(atr.iloc[-1])
            if val > 0:
                return val
    except Exception:
        pass
    # Fallback from signal itself or small default
    return float(signal.get("atr") or signal.get("risk") or 0.001)


async def alert_monitor_loop(broadcast=None) -> None:
    """
    Main loop. `broadcast` is an optional async callable(event_dict) used
    when running inside the API process (ROLE=all) to push over /ws/tape.
    """
    load_states()
    print("[alert] fast monitor loop started", flush=True)
    while True:
        try:
            touch_heartbeat()
            signals = await asyncio.to_thread(_load_open_signals)
            if not signals:
                await asyncio.sleep(ALERT_TICK_SEC)
                continue

            pairs = list({s.get("pair") or s.get("symbol") for s in signals if s.get("pair") or s.get("symbol")})
            prices = await asyncio.to_thread(_fetch_prices_batch, pairs)

            events_to_save = False
            for sig in signals:
                pair = sig.get("pair") or sig.get("symbol")
                if not pair or pair not in prices:
                    continue
                price, age = prices[pair]
                if price <= 0:
                    continue
                atr = _get_atr_for_signal(sig)
                # Optional richer context (score etc.) — keep light for now
                score = sig.get("score") or sig.get("confidence")
                event = evaluate_signal(
                    signal=sig,
                    price=price,
                    atr=atr,
                    feed_age_sec=age,
                    score=float(score) if score is not None else None,
                )
                if event:
                    append_event(event)
                    events_to_save = True
                    if event.get("state") in ("TP_HIT", "SL_HIT"):
                        try:
                            from logger import update_outcome
                        except ImportError:
                            from delivery.logger import update_outcome
                        update_outcome(
                            int(event["signal_id"]),
                            "win" if event["state"] == "TP_HIT" else "loss",
                            auto_retrain=False,
                        )
                    if broadcast:
                        try:
                            await broadcast({
                                "type": "alert",
                                "ts": event["ts"],
                                "alert": event,
                            })
                        except Exception:
                            pass
                    # Telegram for actionable sounds
                    if event.get("sound"):
                        try:
                            from alerts import send_alert_event
                            await asyncio.to_thread(send_alert_event, event)
                        except Exception as te:
                            print(f"[alert] telegram error: {te}", flush=True)
                    print(
                        f"[alert] {event['state']} {event['pair']} "
                        f"dist={event['dist_atr']} sound={event.get('sound')}",
                        flush=True,
                    )

            if events_to_save:
                save_states()

        except Exception as e:
            print(f"[alert] loop error: {e}", flush=True)

        await asyncio.sleep(ALERT_TICK_SEC)
