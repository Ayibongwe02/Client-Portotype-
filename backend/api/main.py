"""Ma-yi FastAPI bridge for React desk (Stage 2/3)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "delivery"))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "execution"))
sys.path.insert(0, str(ROOT / "engine"))

from logger import get_signals, stats, init_db, update_outcome, update_second_opinion  # noqa: E402
from plain_language import confidence_label, display_pair, glossary_markdown  # noqa: E402

try:
    from engine.ml.learner import get_learner
except Exception:
    get_learner = None  # type: ignore

try:
    from engine.ml.monitor import get_live_status, refresh_all_open  # noqa: E402
except Exception:
    get_live_status = None  # type: ignore
    refresh_all_open = None  # type: ignore

try:
    from engine.ml.verdict import compute_verdict  # noqa: E402
except Exception:
    compute_verdict = None  # type: ignore

app = FastAPI(title="Ma-yi Live Command API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Compress JSON/API responses and the SPA's JS/CSS bundles over the wire.
# minimum_size avoids paying the gzip CPU cost on tiny payloads.
app.add_middleware(GZipMiddleware, minimum_size=500)

ENGINE_LOG = ROOT / "delivery" / "logs" / "engine.log"
ORDERS_LOG = ROOT / "execution" / "logs" / "orders.jsonl"
KILL_SWITCH = ROOT / "execution" / "logs" / "kill_switch.flag"
BACKTEST_DIR = ROOT / "backtest" / "reports"
WATCH_LIST = ["EURUSD=X", "GBPUSD=X", "^STOXX50E"]
WATCH_LABELS = {
    "EURUSD=X": "EUR/USD",
    "GBPUSD=X": "GBP/USD",
    "^STOXX50E": "EU50",
}
init_db()

try:
    from api.pair_bias import refresh_pair_bias, load_pair_bias
except Exception:
    try:
        from pair_bias import refresh_pair_bias, load_pair_bias  # type: ignore
    except Exception:
        refresh_pair_bias = None  # type: ignore

        def load_pair_bias():  # type: ignore
            return []

DIST = ROOT / "frontend" / "dist"


class KillSwitchBody(BaseModel):
    enabled: bool


class OutcomeBody(BaseModel):
    outcome: str


class SecondOpinionBody(BaseModel):
    """Payload from sister systems (Sentinel)."""
    final_verdict: str  # CONFIRM | CAUTION | VETO
    combined_score: float = 0.0
    rationale: str = ""
    analyzers: list = []
    source: str = "sentinel"
    trade_id: int | None = None
    pair: str | None = None
    direction: int | None = None
    mayi_score: float | None = None
    extra: dict | None = None


class ScanBody(BaseModel):
    pair: Optional[str] = None
    timeframe: str = "1h"
    mode: str = "replay"  # replay | live
    period: str = "5d"
    refresh_bias: bool = True
    # Deprecated — scans are never gated on ML health. Accepted and ignored
    # so older clients keep working.
    force: bool = False


def _read_jsonl(path: Path, limit: int = 200) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    except OSError:
        return []
    return rows[-limit:][::-1]


def _tail_text(path: Path, max_bytes: int = 80000) -> str:
    if not path.exists():
        return ""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _is_live_signal(s: dict) -> bool:
    return str(s.get("outcome") or "pending").lower() not in ("superseded", "expired")


def _get_live_signals(*, pair: Optional[str] = None, fired_only: bool = False, limit: int = 100) -> list[dict]:
    rows = get_signals(pair=pair, fired_only=fired_only, limit=50_000)
    return [r for r in rows if _is_live_signal(r)][:limit]


def _enrich(s: dict) -> dict:
    s = dict(s)
    s["display_pair"] = display_pair(s.get("pair", ""))
    s["confidence"] = confidence_label(float(s.get("final_score") or 0))
    if get_learner:
        try:
            pred = get_learner().predict(s)
            s["ml_prob_win"] = pred.get("prob_win")
            s["ml_adjusted_score"] = pred.get("adjusted_score")
            s["ml_anomaly"] = pred.get("anomaly")
            s["ml_note"] = pred.get("note")
        except Exception:
            pass
    # Live position-monitor snapshot (re-scored while outcome is still pending)
    ls = s.get("live_status")
    if isinstance(ls, dict):
        s["live_status"] = ls
        s["live_prob_win"] = ls.get("prob_win")
        s["live_conviction"] = ls.get("conviction")
        s["live_noise"] = (ls.get("noise") or {}).get("state")
        s["live_r_multiple"] = (ls.get("mtm") or {}).get("r_multiple")
        s["live_time_in_trade_hours"] = ls.get("time_in_trade_hours")
    # Plain-language verdict: FIRED·ACT NOW / CAUTION / BAD TRADE ... (open trades)
    if compute_verdict is not None:
        try:
            v = compute_verdict(
                s.get("live_status") if isinstance(s.get("live_status"), dict) else None,
                outcome=s.get("outcome") or "pending",
                fallback_prob=s.get("ml_prob_win"),
                prev_verdict=(s.get("live_status") or {}).get("verdict") if isinstance(s.get("live_status"), dict) else None,
            )
            s["verdict"] = v["verdict"]
            s["verdict_label"] = v["label"]
            s["verdict_level"] = v["level"]
            s["verdict_reasons"] = v["reasons"]
            s["verdict_priority"] = v["priority"]
        except Exception:
            pass
    # Sister-system (Sentinel) second opinion, if previously POSTed
    so = s.get("second_opinion")
    if isinstance(so, dict):
        s["second_opinion"] = so
        s["sentinel_verdict"] = so.get("final_verdict")
        s["sentinel_score"] = so.get("combined_score")
        s["sentinel_rationale"] = so.get("rationale")
    return s


class TapeManager:
    """Fan-out for the Stage 3 live tape: broadcasts new signals, orders,
    engine-log lines, and kill-switch flips to every connected WebSocket
    client, and replays a short history to anyone who joins mid-stream."""

    def __init__(self, history_len: int = 200):
        self.clients: set[WebSocket] = set()
        self.history: deque = deque(maxlen=history_len)
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self.clients.add(ws)
        for evt in list(self.history):
            try:
                await ws.send_json(evt)
            except Exception:
                pass

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self.clients.discard(ws)

    async def broadcast(self, event: dict) -> None:
        self.history.append(event)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self.clients.discard(ws)


tape = TapeManager()
_tape_state: dict[str, Any] = {"signals_pos": 0, "orders_pos": 0, "log_pos": 0, "kill": None}


async def _poll_tape_once() -> None:
    signals_path = ROOT / "delivery" / "logs" / "signals.jsonl"
    if signals_path.exists():
        size = signals_path.stat().st_size
        if size > _tape_state["signals_pos"]:
            with open(signals_path, "r", encoding="utf-8") as f:
                f.seek(_tape_state["signals_pos"])
                new = f.read()
                _tape_state["signals_pos"] = f.tell()
            for line in new.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                await tape.broadcast({
                    "type": "signal",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "data": _enrich(row),
                })

    if ORDERS_LOG.exists():
        size = ORDERS_LOG.stat().st_size
        if size > _tape_state["orders_pos"]:
            with open(ORDERS_LOG, "r", encoding="utf-8") as f:
                f.seek(_tape_state["orders_pos"])
                new = f.read()
                _tape_state["orders_pos"] = f.tell()
            for line in new.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                await tape.broadcast({
                    "type": "order",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "data": row,
                })

    if ENGINE_LOG.exists():
        size = ENGINE_LOG.stat().st_size
        if size > _tape_state["log_pos"]:
            with open(ENGINE_LOG, "r", encoding="utf-8", errors="replace") as f:
                f.seek(_tape_state["log_pos"])
                new = f.read()
                _tape_state["log_pos"] = f.tell()
            for line in new.splitlines():
                line = line.strip()
                if line:
                    await tape.broadcast({
                        "type": "log",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "line": line,
                    })

    now_kill = KILL_SWITCH.exists()
    if now_kill != _tape_state["kill"]:
        _tape_state["kill"] = now_kill
        await tape.broadcast({
            "type": "kill_switch",
            "ts": datetime.now(timezone.utc).isoformat(),
            "enabled": now_kill,
        })


async def _tape_watcher() -> None:
    # Prime read offsets to end-of-file so we stream only new events from
    # the moment the API comes up, not the whole backlog in one burst.
    signals_path = ROOT / "delivery" / "logs" / "signals.jsonl"
    _tape_state["signals_pos"] = signals_path.stat().st_size if signals_path.exists() else 0
    _tape_state["orders_pos"] = ORDERS_LOG.stat().st_size if ORDERS_LOG.exists() else 0
    _tape_state["log_pos"] = ENGINE_LOG.stat().st_size if ENGINE_LOG.exists() else 0
    _tape_state["kill"] = KILL_SWITCH.exists()
    while True:
        try:
            await _poll_tape_once()
        except Exception as e:
            try:
                await tape.broadcast({
                    "type": "error",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "message": str(e),
                })
            except Exception:
                pass
        await asyncio.sleep(1.5)


async def _auto_retrain_loop() -> None:
    """Periodically retrain when new labeled outcomes appear (env-gated)."""
    from engine.ml.learner import auto_retrain, _interval_sec, _auto_retrain_enabled
    # Stagger first check so startup scan can finish first
    await asyncio.sleep(20)
    while True:
        try:
            if _auto_retrain_enabled() and get_learner:
                result = auto_retrain(reason="interval")
                if result.get("ok"):
                    await tape.broadcast({
                        "type": "log",
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "line": (
                            f"[ml] auto-retrain (interval) n={result.get('n_samples')} "
                            f"acc={result.get('train_accuracy')}"
                        ),
                    })
        except Exception as e:
            try:
                await tape.broadcast({
                    "type": "log",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "line": f"[ml] auto-retrain interval error: {e}",
                })
            except Exception:
                pass
        try:
            from engine.ml.learner import _interval_sec as _iv
            delay = _iv()
        except Exception:
            delay = 300.0
        await asyncio.sleep(delay)


def _auto_scan_enabled() -> bool:
    # Default TRUE at the code level. This used to default to "false",
    # which only worked out because every shipped deployment path
    # (Dockerfile, docker-compose, render.yaml) separately set
    # AUTO_SCAN_ENABLED=true as an env var. Any other way of running this
    # service — bare `uvicorn api.main:app`, a different PaaS, a systemd
    # unit, a fresh Render service created without the blueprint — skips
    # all of those files, so the unset env var silently fell back to "off"
    # with no error anywhere. That's exactly how the engine can look
    # broken ("no signals ever fire") for no reason a user could see from
    # the app itself. Now the app scans by default regardless of how it's
    # launched; an operator has to opt OUT with AUTO_SCAN_ENABLED=false,
    # not opt in.
    return os.environ.get("AUTO_SCAN_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")


def _auto_scan_interval_sec() -> float:
    try:
        return max(30.0, float(os.environ.get("AUTO_SCAN_INTERVAL_SEC", "3600")))
    except ValueError:
        return 300.0


_TF_SECONDS = {"15m": 900, "1h": 3600, "4h": 14_400, "1d": 86_400}


def _seconds_until_next_bar(timeframe: str, now: Optional[datetime] = None, offset_sec: Optional[float] = None) -> float:
    """Seconds until just after the next bar closes.

    Scanning on a fixed interval from boot drifts away from bar close, so a
    signal can land mid-bar and then age out of the actionable window. When
    AUTO_SCAN_ALIGN_TO_BAR is on (default), the loop wakes shortly after each
    close instead (offset lets the data provider publish the final candle).
    """
    step = _TF_SECONDS.get(timeframe, 3600)
    if offset_sec is None:
        try:
            offset_sec = float(os.environ.get("AUTO_SCAN_BAR_OFFSET_SEC", "75"))
        except ValueError:
            offset_sec = 75.0
    ts = (now or datetime.now(timezone.utc)).timestamp()
    nxt = (int(ts // step) + 1) * step + offset_sec
    if nxt - ts > step:  # already past this bar's offset window
        nxt -= step
    return max(5.0, nxt - ts)


def _align_to_bar_enabled() -> bool:
    return os.environ.get("AUTO_SCAN_ALIGN_TO_BAR", "true").strip().lower() in ("1", "true", "yes", "on")


# In-memory auto-scan status so the UI can show a loading state without
# polling engine.log. Updated by the background loop and exposed on /api/health.
_auto_scan_state: dict[str, Any] = {
    "enabled": True,
    "running": False,
    "last_started": None,
    "last_finished": None,
    "last_ok": None,
    "last_error": None,
    "next_due": None,
    "interval_sec": 3600.0,
}


def get_auto_scan_status() -> dict[str, Any]:
    st = dict(_auto_scan_state)
    st["enabled"] = _auto_scan_enabled()
    st["interval_sec"] = _auto_scan_interval_sec()
    return st


async def _auto_scan_loop() -> None:
    """Recurring engine refresh: reruns the scan on a fixed interval so the
    engines (signals, pair bias, ML model) keep working off fresh data
    without anyone needing to click "Scan now". Env-gated, ON by default —
    disable with AUTO_SCAN_ENABLED=false.

    Env knobs:
      AUTO_SCAN_ENABLED       true/false        (default: true)
      AUTO_SCAN_INTERVAL_SEC  seconds >= 30      (default: 3600 / 1 hour)
      AUTO_SCAN_MODE          replay|live        (default: RUNNER_MODE or replay)
      AUTO_SCAN_TIMEFRAME     e.g. 1h            (default: 1h)
      AUTO_SCAN_PERIOD        e.g. 5d            (default: 5d)
      AUTO_SCAN_PAIR          single pair, optional (default: all watchlist pairs)
      AUTO_SCAN_ON_START      true/false        (default: true — run the
                                                  first pass right after boot
                                                  instead of waiting a full
                                                  interval)
    """
    # Announce the effective config loudly at boot, in stdout/the process
    # logs directly — not just via /api/health — so whoever is running this
    # (however they're running it) can see immediately whether scanning is
    # actually on, without needing to know to check an endpoint first.
    print(
        f"[auto-scan] AUTO_SCAN_ENABLED={_auto_scan_enabled()} "
        f"interval={_auto_scan_interval_sec()}s "
        f"mode={os.environ.get('AUTO_SCAN_MODE', os.environ.get('RUNNER_MODE', 'replay'))} "
        f"timeframe={os.environ.get('AUTO_SCAN_TIMEFRAME', '1h')} "
        f"period={os.environ.get('AUTO_SCAN_PERIOD', '5d')}"
        + ("" if _auto_scan_enabled() else " — scanning is OFF (set AUTO_SCAN_ENABLED=true to enable)"),
        flush=True,
    )
    # Give the API a moment to finish booting before the first pass, then
    # decide whether that first pass runs immediately or waits a full
    # interval. AUTO_SCAN_ON_START is set in every shipped deployment
    # config (Dockerfile/docker-compose/render.yaml) but nothing in the
    # code ever read it — same class of bug as AUTO_SCAN_ENABLED's old
    # default: a knob that looks wired up but silently does nothing.
    # Defaults true (fresh data as soon as the app boots), matching what
    # those configs already assume it does.
    await asyncio.sleep(15)
    on_start = os.environ.get("AUTO_SCAN_ON_START", "true").strip().lower() in ("1", "true", "yes", "on")
    if not on_start and _auto_scan_enabled():
        interval = _auto_scan_interval_sec()
        _auto_scan_state["interval_sec"] = interval
        next_due = datetime.now(timezone.utc).timestamp() + interval
        _auto_scan_state["next_due"] = datetime.fromtimestamp(next_due, tz=timezone.utc).isoformat()
        await asyncio.sleep(interval)
    while True:
        interval = _auto_scan_interval_sec()
        _auto_scan_state["interval_sec"] = interval
        _auto_scan_state["enabled"] = _auto_scan_enabled()
        if not _auto_scan_enabled():
            _auto_scan_state["running"] = False
            _auto_scan_state["next_due"] = None
            await asyncio.sleep(interval)
            continue
        # NOTE: auto-scan is never gated on ML health. Scanning is how new
        # closed outcomes (labels) are produced, so blocking it when the model
        # looks overfit is circular — it removes the only source of the data
        # that would fix the model. Overfitting is handled inside the learner
        # by regularising hyperparameters, not by stopping the feed.
        mode = os.environ.get("AUTO_SCAN_MODE", os.environ.get("RUNNER_MODE", "replay"))
        timeframe = os.environ.get("AUTO_SCAN_TIMEFRAME", "1h")
        period = os.environ.get("AUTO_SCAN_PERIOD", "5d")
        pair = os.environ.get("AUTO_SCAN_PAIR") or None
        started = datetime.now(timezone.utc).isoformat()
        _auto_scan_state.update({
            "running": True,
            "last_started": started,
            "last_error": None,
        })
        try:
            await tape.broadcast({
                "type": "auto_scan",
                "ts": started,
                "status": "started",
                "line": f"[auto-scan] started mode={mode} tf={timeframe}",
            })
        except Exception:
            pass
        try:
            result = await asyncio.to_thread(
                _run_scan,
                pair=pair,
                timeframe=timeframe,
                mode=mode,
                period=period,
                refresh_bias=True,
                reason="auto",
            )
            finished = datetime.now(timezone.utc).isoformat()
            # A process-level success (ok=True) can still mean the scan got
            # no fresh data for one or more pairs (data_ok=False, see
            # _run_scan). Surface that as last_error too — otherwise
            # last_ok=true papers over a live data outage indefinitely.
            last_ok = bool(result.get("ok")) and bool(result.get("data_ok", True))
            last_error = None
            if not result.get("ok"):
                last_error = str(result.get("error") or result.get("detail") or "failed")
            elif result.get("warning"):
                last_error = str(result.get("warning"))
            _auto_scan_state.update({
                "running": False,
                "last_finished": finished,
                "last_ok": last_ok,
                "last_error": last_error,
            })
            summary_line = (
                f"[auto-scan] rerun complete ok={result.get('ok')} "
                f"fired={result.get('fired')} "
                f"bias_count={result.get('bias_count')} "
                f"next in {int(interval)}s"
            )
            if result.get("warning"):
                summary_line += f" | WARNING: {result.get('warning')}"
            await tape.broadcast({
                "type": "auto_scan",
                "ts": finished,
                "status": "finished",
                "ok": result.get("ok"),
                "data_ok": result.get("data_ok"),
                "warning": result.get("warning"),
                "line": summary_line,
            })
            await tape.broadcast({
                "type": "log",
                "ts": finished,
                "line": summary_line,
            })
        except Exception as e:
            finished = datetime.now(timezone.utc).isoformat()
            _auto_scan_state.update({
                "running": False,
                "last_finished": finished,
                "last_ok": False,
                "last_error": str(e),
            })
            try:
                await tape.broadcast({
                    "type": "auto_scan",
                    "ts": finished,
                    "status": "error",
                    "line": f"[auto-scan] error: {e}",
                })
                await tape.broadcast({
                    "type": "log",
                    "ts": finished,
                    "line": f"[auto-scan] error: {e}",
                })
            except Exception:
                pass
        # Schedule next due for UI countdown (aligned to the next bar close
        # unless disabled; never later than the configured interval)
        if _align_to_bar_enabled():
            interval = min(interval, _seconds_until_next_bar(timeframe))
        next_due = datetime.now(timezone.utc).timestamp() + interval
        _auto_scan_state["next_due"] = datetime.fromtimestamp(next_due, tz=timezone.utc).isoformat()
        await asyncio.sleep(interval)


def _monitor_interval_sec() -> float:
    try:
        return max(30.0, float(os.environ.get("MONITOR_INTERVAL_SEC", "300")))
    except ValueError:
        return 300.0


async def _live_monitor_loop() -> None:
    """Periodically re-score open trades and push live_status onto the tape."""
    if refresh_all_open is None:
        return
    # Stagger first run so startup scan / bias refresh can finish first.
    await asyncio.sleep(20)
    while True:
        try:
            results = await asyncio.to_thread(refresh_all_open, persist=True, limit=40)
            for st in results:
                if not st.get("ok"):
                    continue
                try:
                    await tape.broadcast({
                        "type": "live_status",
                        "ts": st.get("ts") or datetime.now(timezone.utc).isoformat(),
                        "signal_id": st.get("signal_id"),
                        "pair": st.get("pair"),
                        "live_status": st,
                    })
                except Exception:
                    pass
        except Exception as e:
            try:
                ENGINE_LOG.parent.mkdir(parents=True, exist_ok=True)
                with open(ENGINE_LOG, "a", encoding="utf-8") as logf:
                    logf.write(f"[monitor] refresh error: {e}\n")
            except Exception:
                pass
        await asyncio.sleep(_monitor_interval_sec())


def _role() -> str:
    return os.environ.get("ROLE", "all").strip().lower()


def _worker_heavy() -> bool:
    return os.environ.get("WORKER_HEAVY", "true").strip().lower() in ("1", "true", "yes", "on")


@app.on_event("startup")
async def _start_background_tasks() -> None:
    """Start loops according to ROLE (api | worker | all)."""
    role = _role()
    # Tape watcher always runs in api/all so the desk receives live events.
    if role in ("api", "all"):
        asyncio.create_task(_tape_watcher())
        # Also tail alerts.jsonl for the new alert events
        asyncio.create_task(_alert_tape_watcher())

    if role == "api":
        # Light process: only serve HTTP + tail files. Heavy work is in worker.
        return

    # worker or all
    if _worker_heavy() or role == "all":
        asyncio.create_task(_auto_retrain_loop())
        asyncio.create_task(_auto_scan_loop())
        asyncio.create_task(_live_monitor_loop())
        # Fast alert state machine
        try:
            from worker.alert_loop import alert_monitor_loop
            async def _broadcast(ev):
                await tape.broadcast(ev)
            asyncio.create_task(alert_monitor_loop(broadcast=_broadcast))
        except Exception as e:
            print(f"[startup] alert_monitor_loop not started: {e}", flush=True)


async def _alert_tape_watcher() -> None:
    """Tail delivery/logs/alerts.jsonl and push new alert events over /ws/tape."""
    path = ROOT / "delivery" / "logs" / "alerts.jsonl"
    pos = path.stat().st_size if path.exists() else 0
    while True:
        try:
            if path.exists():
                size = path.stat().st_size
                if size > pos:
                    with open(path, "r", encoding="utf-8") as f:
                        f.seek(pos)
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                ev = json.loads(line)
                                await tape.broadcast({
                                    "type": "alert",
                                    "ts": ev.get("ts") or datetime.now(timezone.utc).isoformat(),
                                    "alert": ev,
                                })
                            except Exception:
                                pass
                        pos = f.tell()
                elif size < pos:
                    pos = size  # rotated
        except Exception:
            pass
        await asyncio.sleep(1.0)


@app.websocket("/ws/tape")
async def ws_tape(websocket: WebSocket) -> None:
    await tape.connect(websocket)
    try:
        while True:
            # We don't expect the client to send anything — this just keeps
            # the connection open and detects disconnects promptly.
            await websocket.receive_text()
    except WebSocketDisconnect:
        await tape.disconnect(websocket)
    except Exception:
        await tape.disconnect(websocket)


@app.get("/api/health")
def health():
    worker_age = None
    try:
        from engine.alert_state import get_heartbeat_age_sec
        worker_age = get_heartbeat_age_sec()
    except Exception:
        pass
    # crude price-feed age: try a known pair
    feed_age = None
    try:
        from data.candles import load_candles
        df = load_candles("EURUSD=X", "1h", period="2d")
        if df is not None and len(df) > 0:
            import pandas as pd
            last = df.index[-1]
            if hasattr(last, "timestamp"):
                feed_age = max(0.0, datetime.now(timezone.utc).timestamp() - last.timestamp())
    except Exception:
        pass
    return {
        "status": "ok",
        "ts": datetime.now(timezone.utc).isoformat(),
        "role": _role(),
        "kill_switch": KILL_SWITCH.exists(),
        "ml_available": get_learner is not None,
        "spa": DIST.exists() and (DIST / "index.html").exists(),
        "scan_owned": _role() in ("worker", "all"),
        "auto_scan_enabled": _auto_scan_enabled(),
        "auto_scan_interval_sec": _auto_scan_interval_sec(),
        "auto_scan": get_auto_scan_status(),
        "worker_heartbeat_age_sec": worker_age,
        "price_feed_age_sec": feed_age,
        "worker_up": worker_age is not None and worker_age < 60,
    }


@app.get("/api/watchlist")
def watchlist():
    return [{"pair": p, "label": WATCH_LABELS.get(p, p)} for p in WATCH_LIST]


@app.get("/api/reference-price/{pair}")
def reference_price(pair: str):
    """
    Keyless ECB reference rate (via Frankfurter.app) for an FX pair — a
    fallback DISPLAY value only, not a candle. One rate per day, no
    open/high/low/close, and no index coverage (EU50 unsupported). Use this
    to show *something real* when live candles are unavailable; never treat
    it as a substitute for fetch_history() in signal generation.
    """
    from data.frankfurter import fetch_reference_rate

    result = fetch_reference_rate(pair)
    if result is None:
        raise HTTPException(
            404, f"No keyless reference rate available for {pair} (FX pairs only)"
        )
    return {"pair": pair, **result}


@app.get("/api/signals")
def signals(
    pair: Optional[str] = None,
    fired_only: bool = False,
    limit: int = Query(100, le=1000),
):
    return [_enrich(r) for r in _get_live_signals(pair=pair, fired_only=fired_only, limit=limit)]


def _signal_age_sec(bar_time: Any) -> Optional[float]:
    """Seconds between now (UTC) and a signal's bar_time. None if unparseable."""
    import pandas as pd

    if not bar_time:
        return None
    try:
        ts = pd.Timestamp(bar_time)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        return float((pd.Timestamp.now(tz="UTC") - ts).total_seconds())
    except Exception:
        return None


def _signal_fired_age_sec(row: dict) -> Optional[float]:
    """Seconds since this signal was first detected by the engine.

    Uses ``created_at`` (set once, the moment the row is first written — see
    delivery/logger.py) rather than ``bar_time`` (the candle's open time,
    which for a 1h/4h bar stays "current" for the whole hour/4h even though
    nothing new happened). ``created_at`` is what actually answers "how long
    ago did this signal start firing" — falls back to ``ts``/``updated_at``
    for older rows logged before ``created_at`` existed.
    """
    raw = row.get("created_at") or row.get("ts") or row.get("updated_at")
    return _signal_age_sec(raw)


@app.get("/api/signals/top")
def signals_top(
    n: int = Query(5, ge=1, le=50),
    pair: Optional[str] = None,
    open_only: bool = True,
    max_age_min: Optional[float] = Query(
        5.0,
        ge=0,
        description=(
            "Only include signals first detected within this many minutes "
            "(by created_at, i.e. genuinely just fired). Pass 0 or a large "
            "value (e.g. 1440) to fall back to the old bar-staleness-only "
            "behaviour and see everything still 'current' for its candle."
        ),
    ),
):
    """
    Top-N live/open signal candidates sorted by final_score (desc by abs).
    Used by sister systems (e.g. Sentinel) as a clean contract for the
    highest-conviction candidates without dumping the entire log.

    Defaults to signals that actually *started* in the last 5 minutes
    (see ``max_age_min``), not merely ones whose candle hasn't closed yet —
    a 1h/4h bar can otherwise look "fresh" for the entire hour/4h it's open.
    If nothing was detected that recently, falls back to whatever is still
    bar-fresh rather than returning an empty list.
    """
    rows = _get_live_signals(pair=pair, fired_only=True, limit=50_000)
    if open_only:
        try:
            from api.live_signals import actionable_signals
        except ImportError:
            from live_signals import actionable_signals
        rows = actionable_signals(rows)
    # A "pending" signal can stay pending forever in live mode (outcome is
    # only ever simulated during replay — see runner.process_dataframe).
    # Ranking purely by score let an old pending signal that never got a
    # simulated win/loss outrank — and get returned ahead of — a genuinely
    # fresh one, so a caller reading this endpoint for "the current setup"
    # on a pair could be handed entry/sl/tp computed off a candle several
    # days old. Drop anything whose bar is stale relative to its own
    # timeframe before ranking by score, same freshness rule the candles
    # endpoint uses (one bar + weekend allowance).
    # Hard filter — never conditional. A signal whose bar has aged out is
    # stale and must never be returned, even as a fallback: falling through
    # to the pre-filter rows here (the original bug) let a signal days old
    # leak straight past both freshness checks whenever nothing happened to
    # pass either one.
    rows = [
        r for r in rows
        if (age := _signal_age_sec(r.get("bar_time"))) is None
        or age <= _max_signal_bar_age_sec(str(r.get("timeframe") or "1h"))
    ]
    # Tighter, opt-out "just fired" filter: only signals actually detected
    # (created_at) within the last max_age_min minutes. This is what makes
    # "give me what started five minutes ago, not three or four hours ago"
    # true — the bar-staleness check above alone lets a signal sit as
    # "fresh" for its whole 1h/4h candle even when nothing new fired.
    #
    # This filter must never be allowed to zero out a result set that had
    # genuinely fresh (bar-current) candidates in it — created_at is only
    # set the moment a signal first appears, so for the rest of that
    # signal's live hour it will legitimately fail a 5-minute cutoff even
    # though it's still the correct, actionable signal. Only apply the
    # tighter filter when it leaves something; otherwise fall back to the
    # bar-freshness result above.
    if max_age_min:
        rows = [
            r for r in rows
            if (fired_age := _signal_fired_age_sec(r)) is None or fired_age <= max_age_min * 60
        ]
    # Current actionable setups first; score only ranks the remaining unique pairs.
    rows.sort(key=lambda r: str(r.get("bar_time") or ""), reverse=True)
    return [_enrich(r) for r in rows[:n]]


@app.get("/api/stats")
def api_stats(pair: Optional[str] = None):
    return stats(pair=pair)



def _normalize_pair_bias_row(r: dict) -> dict:
    """Ensure desk-facing pair_bias always has bias + score + multi-TF fields."""
    out = dict(r or {})
    htf = str(out.get("htf_bias") or "").lower()
    stf = str(out.get("stf_bias") or "").lower()
    if not out.get("bias"):
        if out.get("aligned") and htf in ("bullish", "bearish"):
            out["bias"] = htf
        elif stf in ("bullish", "bearish"):
            out["bias"] = stf
        elif htf in ("bullish", "bearish"):
            out["bias"] = htf
        else:
            out["bias"] = "neutral"
    if out.get("score") is None:
        score = 0
        if htf == "bullish":
            score += 25
        elif htf == "bearish":
            score -= 25
        if stf == "bullish":
            score += 15
        elif stf == "bearish":
            score -= 15
        if out.get("aligned"):
            score = int(score * 1.25)
        out["score"] = score
    return out


@app.get("/api/live-command")
def live_command():
    rows = _get_live_signals(fired_only=True, limit=50_000)
    try:
        from engine.alert_state import get_all_states, load_states
        load_states()
        alert_states = get_all_states()
    except Exception:
        alert_states = {}
    try:
        from api.live_signals import actionable_signals
    except ImportError:
        from live_signals import actionable_signals
    all_sigs = actionable_signals(rows, alert_states)
    act_now, watch, noise = [], [], []
    for s in all_sigs:
        score = abs(float(s.get("final_score") or 0))
        e = _enrich(s)
        if score >= 70:
            act_now.append(e)
        elif score >= 50:
            watch.append(e)
        elif score >= 40:
            noise.append(e)
    # Forecasted trades for left desk tab (high-score pending, prefer not-yet-fired)
    forecasted = []
    try:
        all_rows = _get_live_signals(fired_only=False, limit=50_000)
        seen_pairs = set()
        for r in sorted(all_rows, key=lambda x: abs(float(x.get("final_score") or 0)), reverse=True):
            outcome = str(r.get("outcome") or "pending").lower()
            if outcome not in ("", "pending", "none", "open"):
                continue
            score = abs(float(r.get("final_score") or 0))
            if score < 45:
                continue
            pair = str(r.get("pair") or "")
            if not pair or pair in seen_pairs:
                continue
            if r.get("fired") and score < 60:
                continue
            seen_pairs.add(pair)
            forecasted.append(_enrich(r))
            if len(forecasted) >= 30:
                break
    except Exception:
        forecasted = list(watch[:15]) + list(noise[:10])
    longs = sum(1 for s in all_sigs if int(s.get("direction") or 0) > 0)
    shorts = sum(1 for s in all_sigs if int(s.get("direction") or 0) < 0)
    pair_bias = []
    try:
        pair_bias = load_pair_bias() if load_pair_bias else []
    except Exception:
        pair_bias = []
    pair_bias = [_normalize_pair_bias_row(r) for r in (pair_bias or [])]
    return {
        "act_now": act_now[:20],
        "watch": watch[:30],
        "noise": noise[:20],
        "forecasted": forecasted[:30],
        "firing": [_enrich(s) for s in all_sigs],
        "bias": {"longs": longs, "shorts": shorts, "net": longs - shorts},
        "pair_bias": pair_bias,
        "stats": stats(),
        "watchlist": [{"pair": p, "label": WATCH_LABELS.get(p, p)} for p in WATCH_LIST],
        "ts": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/backtest/comparison")
def backtest_comparison():
    path = BACKTEST_DIR / "comparison.csv"
    if not path.exists():
        return []
    import csv

    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@app.get("/api/backtest/per-pattern")
def backtest_per_pattern():
    path = BACKTEST_DIR / "per_pattern.csv"
    if not path.exists():
        return []
    import csv

    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@app.get("/api/backtest/score-distribution")
def score_distribution():
    path = BACKTEST_DIR / "score_distribution.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


@app.get("/api/backtest/trades/{pair}")
def backtest_trades(pair: str):
    safe = pair.replace("=", "_").replace("^", "")
    path = BACKTEST_DIR / f"trades_{safe}_1h.csv"
    if not path.exists():
        path = BACKTEST_DIR / f"trades_{pair}_1h.csv"
    if not path.exists():
        raise HTTPException(404, f"No trades for {pair}")
    import csv

    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@app.get("/api/engine-log")
def engine_log(lines: int = 200):
    text = _tail_text(ENGINE_LOG)
    return {"lines": text.splitlines()[-lines:], "path": str(ENGINE_LOG)}


@app.get("/api/orders")
def orders(limit: int = 100):
    return _read_jsonl(ORDERS_LOG, limit=limit)


@app.get("/api/kill-switch")
def get_kill_switch():
    return {"enabled": KILL_SWITCH.exists()}


@app.post("/api/kill-switch")
def set_kill_switch(body: KillSwitchBody):
    KILL_SWITCH.parent.mkdir(parents=True, exist_ok=True)
    if body.enabled:
        KILL_SWITCH.write_text("1")
    else:
        KILL_SWITCH.unlink(missing_ok=True)
    return {"enabled": body.enabled}


def _run_scan(
    *,
    pair: Optional[str] = None,
    timeframe: str = "1h",
    mode: str = "replay",
    period: str = "5d",
    refresh_bias: bool = True,
    reason: str = "manual",
) -> dict:
    """Run the signal engine once. Writes to engine.log so the Log tab and
    live tape update; optionally refreshes multi-TF / COT bias and retrains.

    Shared by the manual POST /api/scan endpoint and the recurring
    auto-scan background loop (AUTO_SCAN_ENABLED) so both paths feed the
    engines through the exact same, well-tested code path.
    """
    mode = (mode or "replay").lower()
    if mode not in ("replay", "live"):
        mode = "replay"
    ENGINE_LOG.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(ROOT / "delivery" / "runner.py"),
        "--mode",
        mode,
        "--timeframe",
        timeframe or "1h",
        "--period",
        period or "5d",
        "--alert",
    ]
    if pair:
        cmd.extend(["--pair", pair])
    else:
        cmd.append("--all-pairs")

    header = (
        f"\n===== SCAN {datetime.now(timezone.utc).isoformat()} "
        f"mode={mode} pair={pair or 'ALL'} tf={timeframe} reason={reason} =====\n"
    )
    try:
        with open(ENGINE_LOG, "a", encoding="utf-8") as logf:
            logf.write(header)
        result = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            # Generous headroom: with rate-limit retries + backoff (up to
            # ~60s/pair) and a stagger between pairs, a full 5-pair scan can
            # legitimately take a few minutes when Yahoo is throttling.
            timeout=600,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
        )
        out = (result.stdout or "") + (("\n" + result.stderr) if result.stderr else "")
        with open(ENGINE_LOG, "a", encoding="utf-8") as logf:
            logf.write(out)
            logf.write(
                f"\n===== SCAN DONE rc={result.returncode} =====\n"
            )
        bias_rows = []
        bias_error = None
        if refresh_bias and refresh_pair_bias is not None:
            try:
                pairs = [pair] if pair else list(WATCH_LIST)
                bias_rows = refresh_pair_bias(pairs=pairs, timeframe=timeframe or "1h")
            except Exception as e:
                bias_error = str(e)
        retrain_result = None
        if result.returncode == 0 and get_learner:
            try:
                from engine.ml.learner import auto_retrain
                # Replay simulates win/loss on fired bars → new labels; retrain if enough new
                retrain_result = auto_retrain(reason="scan")
            except Exception as e:
                retrain_result = {"ok": False, "reason": str(e)}

        # Pull the runner's machine-readable summary (fired count, which
        # pairs it attempted, and — critically — which pairs' live fetch
        # failed) out of stdout. A subprocess that exits 0 only tells us it
        # didn't crash; it says nothing about whether it actually got fresh
        # market data. Without this, "yfinance rate-limited / unreachable
        # for GBPJPY" looked identical to "GBPJPY had nothing to report" —
        # the scan reported ok=true either way, so a data outage for one or
        # more pairs was invisible and their last signal just quietly went
        # stale relative to the pairs that kept fetching fine.
        fired_count = None
        pairs_attempted: list[str] = []
        fetch_errors: list[dict] = []
        for line in (result.stdout or "").splitlines():
            if line.startswith("RUNNER_SUMMARY:"):
                try:
                    summary = json.loads(line[len("RUNNER_SUMMARY:"):])
                    fired_count = summary.get("fired")
                    pairs_attempted = summary.get("pairs_attempted") or []
                    fetch_errors = summary.get("fetch_errors") or []
                except Exception:
                    pass
                break

        failed_pairs = sorted({e.get("pair") for e in fetch_errors if e.get("pair")})
        attempted_set = {p for p in pairs_attempted}
        data_ok = result.returncode == 0 and not fetch_errors
        warning = None
        if fetch_errors:
            if attempted_set and failed_pairs and set(failed_pairs) >= attempted_set:
                warning = (
                    f"Live data fetch failed for every pair attempted this scan "
                    f"({', '.join(failed_pairs)}) — no fresh candles, so no signals "
                    f"could fire. This scan did not update any pair's data. "
                    f"Check network/yfinance access (see DOCKER.md: yfinance rate limits)."
                )
            else:
                warning = (
                    f"Live data fetch failed for: {', '.join(failed_pairs)} — those "
                    f"pairs were not refreshed this scan and their last signal levels "
                    f"are now stale relative to the pairs that did update."
                )

        return {
            "ok": result.returncode == 0,
            # True only when the scan both ran AND actually got fresh data
            # for every pair it attempted. `ok` alone can't tell the two
            # apart — see the comment above.
            "data_ok": data_ok,
            "mode": mode,
            "fired": fired_count,
            "pairs_attempted": pairs_attempted,
            "fetch_errors": fetch_errors,
            "warning": warning,
            "stdout": (result.stdout or "")[-3000:],
            "stderr": (result.stderr or "")[-1500:],
            "bias_refreshed": bool(bias_rows),
            "bias_count": len(bias_rows),
            "bias_error": bias_error,
            "retrain": retrain_result,
        }
    except subprocess.TimeoutExpired:
        with open(ENGINE_LOG, "a", encoding="utf-8") as logf:
            logf.write("\n===== SCAN TIMEOUT =====\n")
        return {"ok": False, "error": "timeout", "detail": "Scan timed out (600s)"}
    except Exception as e:
        return {"ok": False, "error": "exception", "detail": str(e)}


@app.post("/api/scan")
def scan_now(body: ScanBody = ScanBody()):
    """Run the signal engine on demand from the front end (manual trigger).
    Delegates to `_run_scan`, the same function the recurring auto-scan
    background loop uses, so manual and automatic runs behave identically.

    Never gated on ML health — scans are the only source of new closed
    outcomes, so blocking them on an overfit signal is self-defeating.
    """
    result = _run_scan(
        pair=body.pair,
        timeframe=body.timeframe,
        mode=body.mode,
        period=body.period,
        refresh_bias=body.refresh_bias,
        reason="manual",
    )
    if result.get("error") == "timeout":
        raise HTTPException(504, result.get("detail", "Scan timed out"))
    if result.get("error") == "exception":
        raise HTTPException(500, result.get("detail", "Scan failed"))
    return result


@app.get("/api/signals/{signal_id}/live-status")
def signal_live_status(
    signal_id: int,
    refresh: bool = Query(True, description="Force a fresh re-score against latest candles"),
):
    """Live conviction / MTM / noise state for an open (or recently closed) trade.

    Reuses the existing MLLearner — does not train a second model. Sentiment
    and COT remain the values stored on the signal (slow-moving context).
    """
    if get_live_status is None:
        raise HTTPException(503, "live monitor unavailable")
    st = get_live_status(signal_id, refresh=refresh)
    if st is None:
        raise HTTPException(404, f"signal {signal_id} not found")
    return st


@app.post("/api/monitor/refresh")
def monitor_refresh(limit: int = Query(40, ge=1, le=100)):
    """Manually re-score all open pending trades (also runs on a background loop)."""
    if refresh_all_open is None:
        raise HTTPException(503, "live monitor unavailable")
    results = refresh_all_open(persist=True, limit=limit)
    ok = sum(1 for r in results if r.get("ok"))
    return {"ok": True, "evaluated": len(results), "succeeded": ok, "results": results}


@app.get("/api/monitor/open")
def monitor_open(
    refresh: bool = Query(False, description="Force a fresh re-score of every open trade before returning"),
    limit: int = Query(40, ge=1, le=100),
):
    """Open (pending) fired trades with live_status — primary feed for the Monitor page.

    Optionally runs a full refresh first so the desk gets current conviction /
    MTM / noise without waiting for the background loop.
    """
    if refresh and refresh_all_open is not None:
        try:
            refresh_all_open(persist=True, limit=limit)
        except Exception:
            pass
    rows = _get_live_signals(fired_only=True, limit=50_000)
    open_rows = [
        r
        for r in rows
        if str(r.get("outcome") or "pending").lower() in ("pending", "", "none")
    ]

    def _sort_key(r: dict) -> tuple:
        ls = r.get("live_status") if isinstance(r.get("live_status"), dict) else {}
        ts = str(ls.get("ts") or r.get("updated_at") or r.get("bar_time") or "")
        return (-abs(float(r.get("final_score") or 0)), ts)

    open_rows.sort(key=_sort_key)
    enriched = [_enrich(r) for r in open_rows]
    # Most urgent first: BAD TRADE > CAUTION > ACT NOW > RUNNING > WATCH.
    enriched.sort(
        key=lambda r: (-int(r.get("verdict_priority") or 0), -abs(float(r.get("final_score") or 0)))
    )
    enriched = enriched[:limit]
    ml_block = None
    if get_learner:
        try:
            ml_block = get_learner().status()
        except Exception:
            ml_block = None
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "count": len(enriched),
        "trades": enriched,
        "ml": ml_block,
    }


@app.get("/api/monitor/ideas")
def monitor_ideas(
    hours: float = Query(4.0, ge=0.5, le=48, description="Lookback window in hours for closed trades"),
    limit: int = Query(40, ge=1, le=100),
):
    """Ideas derived from closed (win/loss) trades in the last N hours.

    Continuous feed for the dedicated Monitor page: pattern hit-rates,
    pair/direction skew, and short plain-language ideas the desk can act on.
    """
    from datetime import timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = get_signals(fired_only=True, limit=1000)
    closed: list[dict] = []
    for r in rows:
        oc = str(r.get("outcome") or "").lower()
        if oc not in ("win", "loss"):
            continue
        # Prefer updated_at / closed timestamp; fall back to bar_time
        ts_raw = r.get("updated_at") or r.get("closed_at") or r.get("bar_time") or r.get("ts")
        if not ts_raw:
            continue
        try:
            import pandas as pd
            ts = pd.Timestamp(ts_raw)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            else:
                ts = ts.tz_convert("UTC")
            if ts.to_pydatetime() < cutoff:
                continue
        except Exception:
            continue
        closed.append(r)

    closed.sort(
        key=lambda r: str(r.get("updated_at") or r.get("bar_time") or ""),
        reverse=True,
    )
    closed = closed[:limit]

    # Aggregate pattern / pair / direction performance
    by_pattern: dict[str, dict] = {}
    by_pair: dict[str, dict] = {}
    wins = losses = 0
    for r in closed:
        oc = str(r.get("outcome") or "").lower()
        if oc == "win":
            wins += 1
        else:
            losses += 1
        pat = str(r.get("pattern") or "unknown")
        pair = str(r.get("pair") or "?")
        direction = int(r.get("direction") or 0)
        for bucket, key in ((by_pattern, pat), (by_pair, pair)):
            b = bucket.setdefault(key, {"wins": 0, "losses": 0, "n": 0, "sum_score": 0.0})
            b["n"] += 1
            b["sum_score"] += float(r.get("final_score") or 0)
            if oc == "win":
                b["wins"] += 1
            else:
                b["losses"] += 1
        # track direction inside pair
        by_pair[pair].setdefault("long_wins", 0)
        by_pair[pair].setdefault("long_losses", 0)
        by_pair[pair].setdefault("short_wins", 0)
        by_pair[pair].setdefault("short_losses", 0)
        if direction > 0:
            if oc == "win":
                by_pair[pair]["long_wins"] += 1
            else:
                by_pair[pair]["long_losses"] += 1
        elif direction < 0:
            if oc == "win":
                by_pair[pair]["short_wins"] += 1
            else:
                by_pair[pair]["short_losses"] += 1

    ideas: list[dict] = []
    total = wins + losses
    if total == 0:
        ideas.append({
            "kind": "info",
            "title": "No closed trades in window",
            "detail": f"No win/loss outcomes in the last {hours:g}h. Ideas will appear as trades close.",
            "priority": 0,
        })
    else:
        wr = wins / total
        ideas.append({
            "kind": "summary",
            "title": f"Last {hours:g}h: {wins}W / {losses}L ({wr*100:.0f}% WR)",
            "detail": f"{total} closed trades. Use pattern and pair skew below to bias the next scans.",
            "priority": 10,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wr, 3),
        })

        # Pattern ideas
        for pat, b in sorted(by_pattern.items(), key=lambda x: -x[1]["n"]):
            n = b["n"]
            if n < 1:
                continue
            pwr = b["wins"] / n if n else 0
            avg = b["sum_score"] / n if n else 0
            if n >= 2 and pwr >= 0.6:
                ideas.append({
                    "kind": "pattern_hot",
                    "title": f"Pattern hot: {pat}",
                    "detail": f"{b['wins']}W/{b['losses']}L over {n} closes · avg score {avg:+.0f}. Favour setups with this pattern.",
                    "priority": 8,
                    "pattern": pat,
                    "win_rate": round(pwr, 3),
                    "n": n,
                })
            elif n >= 2 and pwr <= 0.35:
                ideas.append({
                    "kind": "pattern_cold",
                    "title": f"Pattern cold: {pat}",
                    "detail": f"{b['wins']}W/{b['losses']}L over {n} closes. Reduce size or skip until hit-rate recovers.",
                    "priority": 7,
                    "pattern": pat,
                    "win_rate": round(pwr, 3),
                    "n": n,
                })

        # Pair / direction ideas
        for pair, b in sorted(by_pair.items(), key=lambda x: -x[1]["n"]):
            n = b["n"]
            if n < 2:
                continue
            lw, ll = b.get("long_wins", 0), b.get("long_losses", 0)
            sw, sl = b.get("short_wins", 0), b.get("short_losses", 0)
            long_n, short_n = lw + ll, sw + sl
            if long_n >= 2 and (lw / long_n) >= 0.65:
                ideas.append({
                    "kind": "pair_bias",
                    "title": f"{pair} longs working",
                    "detail": f"Longs {lw}W/{ll}L in last {hours:g}h. Bias toward long structure on this pair.",
                    "priority": 6,
                    "pair": pair,
                    "side": "long",
                })
            if short_n >= 2 and (sw / short_n) >= 0.65:
                ideas.append({
                    "kind": "pair_bias",
                    "title": f"{pair} shorts working",
                    "detail": f"Shorts {sw}W/{sl}L in last {hours:g}h. Bias toward short structure on this pair.",
                    "priority": 6,
                    "pair": pair,
                    "side": "short",
                })
            if long_n >= 2 and (lw / long_n) <= 0.3:
                ideas.append({
                    "kind": "pair_avoid",
                    "title": f"Avoid {pair} longs",
                    "detail": f"Longs {lw}W/{ll}L recently. Wait for clearer multi-TF alignment before longing.",
                    "priority": 5,
                    "pair": pair,
                    "side": "long",
                })
            if short_n >= 2 and (sw / short_n) <= 0.3:
                ideas.append({
                    "kind": "pair_avoid",
                    "title": f"Avoid {pair} shorts",
                    "detail": f"Shorts {sw}W/{sl}L recently. Wait for clearer multi-TF alignment before shorting.",
                    "priority": 5,
                    "pair": pair,
                    "side": "short",
                })

    ideas.sort(key=lambda x: -int(x.get("priority") or 0))
    ml_block = None
    if get_learner:
        try:
            ml_block = get_learner().status()
        except Exception:
            ml_block = None

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "hours": hours,
        "closed_count": len(closed),
        "wins": wins,
        "losses": losses,
        "trades": [_enrich(r) for r in closed],
        "ideas": ideas,
        "by_pattern": {
            k: {**v, "win_rate": round(v["wins"] / v["n"], 3) if v["n"] else 0}
            for k, v in by_pattern.items()
        },
        "by_pair": {
            k: {**v, "win_rate": round(v["wins"] / v["n"], 3) if v["n"] else 0}
            for k, v in by_pair.items()
        },
        "ml": ml_block,
    }


@app.patch("/api/signals/{signal_id}/outcome")
def set_outcome(signal_id: int, body: OutcomeBody):
    if body.outcome not in ("win", "loss", "pending"):
        raise HTTPException(400, "invalid outcome")
    update_outcome(signal_id, body.outcome, auto_retrain=False)
    retrain_result = None
    if get_learner and body.outcome in ("win", "loss"):
        try:
            from engine.ml.learner import auto_retrain
            # force=False → respects min_new_labels + cooldown; first labels still train when pool ≥ min
            retrain_result = auto_retrain(reason=f"outcome:{signal_id}:{body.outcome}")
            if retrain_result.get("ok"):
                line = (
                    f"[ml] auto-retrain ok n={retrain_result.get('n_samples')} "
                    f"acc={retrain_result.get('train_accuracy')} "
                    f"trigger=outcome:{signal_id}"
                )
                try:
                    ENGINE_LOG.parent.mkdir(parents=True, exist_ok=True)
                    with open(ENGINE_LOG, "a", encoding="utf-8") as logf:
                        logf.write(line + "\n")
                except Exception:
                    pass
        except Exception as e:
            retrain_result = {"ok": False, "reason": str(e)}
    return {"id": signal_id, "outcome": body.outcome, "retrain": retrain_result}


@app.post("/api/signals/{signal_id}/second-opinion")
def post_second_opinion(signal_id: int, body: SecondOpinionBody):
    """Accept a sister-system (Sentinel) Confirm/Caution/Veto for a signal.

    Stored on the signal row and surfaced via /api/signals enrichment so the
    React desk can show the verdict inline.
    """
    verdict = (body.final_verdict or "").upper().strip()
    if verdict not in ("CONFIRM", "CAUTION", "VETO"):
        raise HTTPException(400, "final_verdict must be CONFIRM, CAUTION, or VETO")
    opinion = body.model_dump()
    opinion["final_verdict"] = verdict
    from datetime import datetime, timezone
    opinion["received_at"] = datetime.now(timezone.utc).isoformat()
    ok = update_second_opinion(signal_id, opinion)
    if not ok:
        raise HTTPException(404, f"signal id {signal_id} not found")
    return {"ok": True, "id": signal_id, "second_opinion": opinion}


@app.get("/api/signals/{signal_id}/second-opinion")
def get_second_opinion(signal_id: int):
    rows = get_signals(limit=10_000)
    for r in rows:
        if int(r.get("id", -1)) == int(signal_id):
            so = r.get("second_opinion")
            if not so:
                raise HTTPException(404, "no second opinion recorded")
            return so
    raise HTTPException(404, f"signal id {signal_id} not found")


@app.get("/api/pair-bias")
def get_pair_bias():
    """Cached multi-TF / structure / zone / COT divergence snapshot."""
    rows = load_pair_bias() if load_pair_bias else []
    rows = [_normalize_pair_bias_row(r) for r in (rows or [])]
    return {"rows": rows, "count": len(rows)}


@app.post("/api/pair-bias/refresh")
def post_pair_bias_refresh(timeframe: str = "1h"):
    if refresh_pair_bias is None:
        raise HTTPException(503, "pair_bias module unavailable")
    rows = refresh_pair_bias(timeframe=timeframe)
    return {"ok": True, "count": len(rows), "rows": rows}


@app.get("/api/glossary")
def glossary():
    try:
        md = glossary_markdown()
    except Exception as e:
        return {"markdown": f"### Glossary\n\n_(unavailable: {e})_"}
    return {"markdown": md or "### Glossary\n\n_(empty)_"}


@app.get("/api/ml/status")
def ml_status():
    if not get_learner:
        return {
            "available": False,
            "health": "unavailable",
            "message": "ML learner failed to import — check model.joblib / engine.ml.learner in container logs",
            "n_samples": 0,
        }
    try:
        raw = get_learner().status()
    except Exception as e:
        return {
            "available": False,
            "health": "error",
            "message": f"ML status() failed: {e}",
            "n_samples": 0,
        }

    # Flatten to match the frontend's MlStatus contract (see
    # HANDOVER_BLANK_SCREEN_BUG.md): the frontend expects `health` to be a
    # plain string, not the nested object the learner produces internally.
    health = raw.get("health") or {}
    walk_forward = raw.get("walk_forward") or {}

    # Always send a human-readable line so the desk never has to show a
    # placeholder like "Waiting for backend ML status…".
    detail = health.get("detail") if isinstance(health, dict) else None
    rec = detail.get("recommendation") if isinstance(detail, dict) else None
    if not raw.get("trained"):
        message = raw.get("model_discard_reason") or "Model is not trained yet — it trains once enough closed trades exist."
    else:
        message = rec or "Model loaded."
    return {
        **raw,
        "message": message,
        "health": health.get("state", "unknown") if isinstance(health, dict) else health,
        "health_detail": health if isinstance(health, dict) else None,
        "n_samples": raw.get("n_train"),
        "train_acc": raw.get("train_accuracy"),
        "walk_forward": walk_forward.get("accuracy") if isinstance(walk_forward, dict) else walk_forward,
        "walk_forward_detail": walk_forward if isinstance(walk_forward, dict) else None,
        "last_train": raw.get("last_fit"),
        "paused": health.get("learning_paused") if isinstance(health, dict) else None,
        "explore": health.get("explore_mode") if isinstance(health, dict) else None,
    }


@app.post("/api/forecast/test")
def forecast_test():
    """Load the forecast model and run one synthetic forecast; reports which
    stage fails (switch / packages / model download / predict)."""
    from engine.ml.forecast import self_test

    return self_test()


@app.post("/api/ml/retrain")
def ml_retrain():
    if not get_learner:
        raise HTTPException(503, "ML not available")
    # Manual button always forces a fit attempt
    try:
        from engine.ml.learner import auto_retrain
        return auto_retrain(reason="manual", force=True)
    except Exception:
        return get_learner().fit_from_logs()


def _parse_label_bytes(name: str, data: bytes) -> list[dict]:
    """Parse CSV / JSON / JSONL bytes into a list of trade dicts."""
    import csv
    import io
    import json as _json

    name_l = (name or "").lower()
    text = data.decode("utf-8", errors="replace").strip()
    if not text:
        return []
    rows: list[dict] = []
    if name_l.endswith(".jsonl") or name_l.endswith(".ndjson"):
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(_json.loads(line))
            except _json.JSONDecodeError:
                continue
        return rows
    if name_l.endswith(".json"):
        try:
            payload = _json.loads(text)
        except _json.JSONDecodeError:
            return []
        if isinstance(payload, list):
            return [r for r in payload if isinstance(r, dict)]
        if isinstance(payload, dict):
            for key in ("trades", "labels", "rows", "data", "signals"):
                if isinstance(payload.get(key), list):
                    return [r for r in payload[key] if isinstance(r, dict)]
            return [payload]
        return []
    # CSV (default)
    # strip BOM
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        if not row:
            continue
        cleaned = {str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
        if cleaned:
            rows.append(cleaned)
    return rows


@app.post("/api/ml/import-labels")
async def ml_import_labels(
    file: UploadFile = File(...),
    retrain: bool = Query(True, description="Force retrain after import"),
):
    """Upload a .zip / .csv / .json / .jsonl of closed trades to feed the learner.

    Use when scans are not producing new labels (stale ML). Accepted columns
    include outcome/result, pair/symbol, direction/side, entry, sl, tp, pattern,
    score, timeframe, bar_time. Win/loss can also be inferred from pnl.
    """
    if not get_learner:
        raise HTTPException(503, "ML not available")
    filename = file.filename or "upload.bin"
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Empty upload")
    if len(raw) > 40 * 1024 * 1024:
        raise HTTPException(413, "Upload too large (max 40MB)")

    collected: list[dict] = []
    sources: list[str] = []
    lower = filename.lower()
    if lower.endswith(".zip"):
        import io
        import zipfile
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise HTTPException(400, "Invalid zip file")
        for info in zf.infolist():
            if info.is_dir() or info.filename.startswith("__MACOSX"):
                continue
            base = info.filename.split("/")[-1]
            bl = base.lower()
            if not (bl.endswith(".csv") or bl.endswith(".json") or bl.endswith(".jsonl") or bl.endswith(".ndjson")):
                continue
            try:
                data = zf.read(info)
            except Exception:
                continue
            part = _parse_label_bytes(base, data)
            if part:
                collected.extend(part)
                sources.append(f"{base}:{len(part)}")
    else:
        part = _parse_label_bytes(filename, raw)
        collected.extend(part)
        sources.append(f"{filename}:{len(part)}")

    if not collected:
        raise HTTPException(
            400,
            "No trade rows found. Provide CSV/JSON/JSONL with an outcome (win/loss) or pnl column.",
        )

    learner = get_learner()
    result = learner.import_labels(collected, retrain=retrain)
    result["sources"] = sources
    result["filename"] = filename
    return result


@app.get("/api/ml/insights")
def ml_insights():
    if not get_learner:
        return {"insights": [], "available": False}
    return {"insights": get_learner().insights(), "available": True}



_TF_SECONDS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


def _max_candle_age_sec(timeframe: str) -> float:
    """How old the newest cached candle may be before we refetch.

    One bar plus a 25% grace. FX is closed at weekends, so we allow up to
    ~3 days on top — otherwise every Sunday request would hammer yfinance for
    data that genuinely does not exist yet.

    Cache-refetch use only. Do NOT reuse this for judging whether a signal's
    own bar is still "current" (see ``_max_signal_bar_age_sec``) — the
    3-day weekend allowance is specific to deciding when to hit yfinance
    again, not to how long a signal should be considered live.
    """
    bar = _TF_SECONDS.get(timeframe, 3600)
    return bar * 1.25 + 259_200


def _max_signal_bar_age_sec(timeframe: str) -> float:
    """How old a signal's bar_time may be for the signal to still be "live".

    One bar plus a 25% grace — no weekend allowance. Unlike
    ``_max_candle_age_sec`` (which governs when to refetch a possibly-stale
    cache and legitimately needs to tolerate a closed weekend market), this
    governs whether a *signal* is still the current setup for its candle.
    Reusing the cache function here let signals up to ~3 days old pass as
    "fresh", which was the original "signals 3-4 hours stale" complaint.
    """
    bar = _TF_SECONDS.get(timeframe, 3600)
    return bar * 1.25


def _candle_age_sec(df) -> Optional[float]:
    """Seconds between now (UTC) and the open time of the newest row."""
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return None
    try:
        last = df.index[-1]
        if not isinstance(last, pd.Timestamp):
            last = pd.Timestamp(last)
        last = last.tz_localize("UTC") if last.tzinfo is None else last.tz_convert("UTC")
        return float((pd.Timestamp.now(tz="UTC") - last).total_seconds())
    except Exception:
        return None


@app.get("/api/candles/{pair}")
def get_candles(
    pair: str,
    timeframe: str = Query("1h", description="15m | 1h | 4h | 1d"),
    limit: int = Query(120, ge=20, le=500),
    period: str = Query("60d"),
):
    """OHLC candles for charting.

    Answers **immediately** from cache or a synthetic stand-in series so the
    desk never blocks on yfinance (which often hangs >15s from datacenter IPs
    and used to blank the chart on every refresh / 15s poll). A background
    thread refreshes from yfinance with a 12s timeout; subsequent requests
    pick up the new CSV.

    Response always includes `source`, `stale`, `age_sec`, `as_of`, `fetched_at`.
    """
    import pandas as pd
    from data.candles import load_cached, fetch_history

    # Normalize pair (allow EURUSD or EURUSD=X)
    raw = pair
    if pair.upper() in ("US30", "DJI"):
        pair = "^DJI"
    elif pair.upper() in ("EU50", "STOXX50E"):
        pair = "^STOXX50E"
    elif "=" not in pair and not pair.startswith("^"):
        pair = f"{pair}=X" if not pair.endswith("=X") else pair

    df = None
    source = "cache"
    stale = False

    cached = None
    cached_age = None
    try:
        cached = load_cached(pair, timeframe)
        cached_age = _candle_age_sec(cached)
    except Exception:
        cached = None

    fresh_enough = (
        cached is not None
        and not cached.empty
        and cached_age is not None
        and cached_age <= _max_candle_age_sec(timeframe)
    )

    if fresh_enough:
        df = cached
        source = "cache"
    elif cached is not None and not cached.empty:
        # Serve stale cache immediately; kick off background refresh.
        df = cached
        source = "cache-stale"
        stale = True
        _schedule_candle_refresh(pair, timeframe, period)
    else:
        # No cache at all — synthetic stand-in so the chart has something to
        # paint, then refresh in background.
        try:
            from data._synthetic import generate_synthetic_candles
            from data.instruments import get_instrument
            try:
                inst = get_instrument(pair)
                start_price = float(inst.typical_price)
            except Exception:
                start_price = 1.085 if "JPY" not in pair.upper() else 150.0
                if "DJI" in pair.upper() or "US30" in pair.upper():
                    start_price = 38000.0
            freq = {"15m": "15min", "1h": "1h", "4h": "4h", "1d": "1D"}.get(timeframe, "1h")
            df = generate_synthetic_candles(n=max(limit, 200), start_price=start_price, freq=freq)
            source = "synthetic"
            stale = True
        except Exception as e:
            raise HTTPException(503, f"No candle data for {raw} @ {timeframe}: {e}")
        _schedule_candle_refresh(pair, timeframe, period)

    if df is None or df.empty:
        raise HTTPException(404, f"Empty candle series for {pair} @ {timeframe}")

    # Ensure columns
    cols = {c.lower(): c for c in df.columns}
    def col(name):
        for k, v in cols.items():
            if k == name.lower():
                return v
        return name

    df = df.tail(limit).copy()
    # reset index for JSON
    if df.index.name or isinstance(df.index, pd.DatetimeIndex):
        df = df.reset_index()
    time_col = None
    for candidate in ("Datetime", "datetime", "Date", "date", "index"):
        if candidate in df.columns:
            time_col = candidate
            break
    if time_col is None:
        df["Datetime"] = pd.RangeIndex(len(df))
        time_col = "Datetime"

    rows = []
    for _, r in df.iterrows():
        ts = r[time_col]
        if hasattr(ts, "isoformat"):
            ts = ts.isoformat()
        else:
            ts = str(ts)
        try:
            o = float(r[col("Open")])
            h = float(r[col("High")])
            l = float(r[col("Low")])
            c = float(r[col("Close")])
        except Exception:
            continue
        vol = 0.0
        try:
            vol = float(r[col("Volume")])
        except Exception:
            pass
        rows.append({"t": ts, "o": o, "h": h, "l": l, "c": c, "v": vol})

    age_sec = _candle_age_sec(df.set_index(time_col)) if time_col in df.columns else None

    return {
        "pair": pair,
        "timeframe": timeframe,
        "source": source,
        "stale": bool(stale),
        # Age of the newest bar, in seconds. The UI uses this to show how old
        # the chart really is instead of implying everything is live.
        "age_sec": round(age_sec) if age_sec is not None else None,
        "as_of": rows[-1]["t"] if rows else None,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "count": len(rows),
        "candles": rows,
    }


# Background yfinance refresh: at most one in-flight per (pair, timeframe).
_candle_refresh_lock = threading.Lock()
_candle_refresh_inflight: set[tuple[str, str]] = set()


def _schedule_candle_refresh(pair: str, timeframe: str, period: str = "60d") -> None:
    """Fire-and-forget yfinance refresh with a hard 12s timeout."""
    key = (pair, timeframe)
    with _candle_refresh_lock:
        if key in _candle_refresh_inflight:
            return
        _candle_refresh_inflight.add(key)

    def _worker() -> None:
        try:
            from data.candles import fetch_history
            # Run fetch in a daemon thread with join-timeout so a hung
            # yfinance call cannot pin the worker forever.
            result: list = []
            err: list = []

            def _do_fetch() -> None:
                try:
                    result.append(fetch_history(pair, timeframe, period=period))
                except Exception as e:
                    err.append(e)

            t = threading.Thread(target=_do_fetch, daemon=True)
            t.start()
            t.join(timeout=12.0)
            if t.is_alive():
                # Hung — abandon; next request can try again after key is cleared.
                print(f"[candles] background refresh timed out after 12s for {pair} @ {timeframe}", flush=True)
            elif err:
                print(f"[candles] background refresh failed for {pair} @ {timeframe}: {err[0]}", flush=True)
            else:
                print(f"[candles] background refresh ok for {pair} @ {timeframe}", flush=True)
        finally:
            with _candle_refresh_lock:
                _candle_refresh_inflight.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


@app.get("/api/candles")
def get_candles_query(
    pair: str = Query(...),
    timeframe: str = Query("1h"),
    limit: int = Query(120, ge=20, le=500),
    period: str = Query("60d"),
):
    return get_candles(pair=pair, timeframe=timeframe, limit=limit, period=period)


# ---------------------------------------------------------------------------
# Phase 2 / 3 — Alert state machine endpoints
# ---------------------------------------------------------------------------

@app.get("/api/signals/states")
def api_signal_states():
    """Current per-signal state machine status."""
    try:
        from engine.alert_state import get_all_states, load_states
        load_states()
        hidden_ids = {
            str(r.get("id"))
            for r in get_signals(fired_only=True, limit=50_000)
            if str(r.get("outcome") or "").lower() in ("superseded", "expired")
        }
        states = {sid: state for sid, state in get_all_states().items() if sid not in hidden_ids}
        return {"ok": True, "states": states}
    except Exception as e:
        return {"ok": False, "error": str(e), "states": {}}


@app.get("/api/alerts")
def api_alerts(since: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=500)):
    """Alert history (JSON lines from alerts.jsonl)."""
    try:
        from engine.alert_state import get_alerts_since
        return {"ok": True, "alerts": get_alerts_since(since_ts=since, limit=limit)}
    except Exception as e:
        return {"ok": False, "error": str(e), "alerts": []}


class AlertAckBody(BaseModel):
    note: str = ""


@app.post("/api/alerts/{alert_id}/ack")
def api_alert_ack(alert_id: str, body: AlertAckBody = AlertAckBody()):
    """Acknowledge an alert (best-effort journal note)."""
    # Persist a lightweight ack file; full journal can come later
    ack_path = ROOT / "delivery" / "logs" / "alert_acks.jsonl"
    ack_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "id": alert_id,
        "ts": datetime.now(timezone.utc).isoformat(),
        "note": body.note,
    }
    with open(ack_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return {"ok": True, "ack": rec}


@app.get("/api/alert-settings")
def api_alert_settings_get():
    """Server-side defaults (client still owns localStorage preferences)."""
    return {
        "ok": True,
        "defaults": {
            "ALERT_TICK_SEC": float(os.environ.get("ALERT_TICK_SEC", "15")),
            "ALERT_ARM_ATR": float(os.environ.get("ALERT_ARM_ATR", "0.75")),
            "ALERT_REARM_ATR": float(os.environ.get("ALERT_REARM_ATR", "1.0")),
            "ALERT_ENTER_CHASE_ATR": float(os.environ.get("ALERT_ENTER_CHASE_ATR", "0.25")),
            "ALERT_FEED_MAX_AGE_SEC": float(os.environ.get("ALERT_FEED_MAX_AGE_SEC", "120")),
            "ALERT_COOLDOWN_SEC": float(os.environ.get("ALERT_COOLDOWN_SEC", "300")),
        },
    }


@app.post("/api/alert-settings")
def api_alert_settings_post():
    """Placeholder — settings are primarily client-side; server accepts no-op for now."""
    return {"ok": True, "message": "client-side settings preferred; server defaults unchanged"}


# ---- Phase 4: Glance companion endpoints ----

@app.get("/api/performance/summary")
def api_performance_summary():
    """Live vs backtest summary for Performance page. OOS numbers only for live."""
    live = {"wins": 0, "losses": 0, "pending": 0, "win_rate": 0.0, "expectancy": None}
    try:
        st = stats()
        if isinstance(st, dict):
            live = {
                "wins": int(st.get("wins") or 0),
                "losses": int(st.get("losses") or 0),
                "pending": int(st.get("pending") or 0),
                "win_rate": float(st.get("win_rate") or 0.0),
                "expectancy": st.get("expectancy"),
            }
    except Exception:
        pass
    by_pattern = []
    by_pair = []
    gate_table = None
    try:
        # Full log (not just the newest 500 rows), de-duplicated so repeated
        # scans of the same bar don't inflate sample sizes.
        import edge_gate as _eg
        rows = get_signals(limit=10_000_000) or []
        gate_table = _eg.build_table(rows)
        buckets = gate_table["buckets"]
        for key, b in sorted(buckets.items(), key=lambda kv: -kv[1]["n"]):
            if key.startswith("P:"):
                dec = _eg.decide(gate_table, key[2:], "", "")
                by_pattern.append({
                    "pattern": key[2:], "n": b["n"], "win_rate": b["win_rate"],
                    "expectancy_r": round(b["expectancy_r"], 3),
                    "gate": "allow" if b["n"] >= _eg.min_n() and b["expectancy_r"] >= _eg.min_expectancy()
                            else ("block" if b["n"] >= _eg.min_n() else "insufficient"),
                })
    except Exception:
        pass
    return {
        "ok": True,
        "live": live,
        "backtest": _phase5_backtest_summary(),
        "by_pattern": by_pattern,
        "by_pair": by_pair,
        "breakeven_win_rate": round(1.0 / (1.0 + gate_table["rr"]), 3) if gate_table else None,
    }


@app.get("/api/performance/calibration")
def api_performance_calibration():
    report_path = ROOT / "engine" / "ml" / "ensemble_report.json"
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text())
            chal = report.get("challenger") or {}
            return {
                "ok": True,
                "bins": chal.get("calibration") or [],
                "brier": chal.get("brier"),
                "auc": chal.get("auc"),
                "log_loss": chal.get("log_loss"),
                "message": None if chal.get("available") else chal.get("reason"),
            }
        except Exception as e:
            return {"ok": True, "bins": [], "brier": None, "message": str(e)}
    return {
        "ok": True,
        "bins": [],
        "brier": None,
        "message": "Run ensemble evaluation to fill the reliability curve",
    }


def _phase5_backtest_summary():
    path = ROOT / "data" / "store" / "ml" / "factory_labels.jsonl"
    if not path.exists():
        return None
    wins = losses = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("outcome") == "win":
                wins += 1
            elif row.get("outcome") == "loss":
                losses += 1
    except Exception:
        return None
    n = wins + losses
    return {
        "trades": n,
        "win_rate": (wins / n) if n else 0.0,
        "expectancy": None,
        "source": "label_factory",
    }


@app.get("/api/model/lab")
def api_model_lab():
    out = {
        "ok": True,
        "health": "unknown",
        "n_samples": None,
        "feature_importance": [],
        "champion": None,
        "challenger": None,
        "drift": {"status": "not_computed", "psi": None},
        "forecast": {
            "enabled": os.environ.get("FORECAST_ENABLED", "false").lower() in ("1", "true", "yes"),
            "model_id": os.environ.get("FORECAST_MODEL_ID", "amazon/chronos-bolt-small"),
            "available": False,
        },
        "message": "Drift and forecast are display-only",
    }
    try:
        if get_learner is not None:
            learner = get_learner()
            status = learner.status() if hasattr(learner, "status") else {}
            if isinstance(status, dict):
                out["health"] = status.get("health") or status.get("state") or out["health"]
                out["n_samples"] = status.get("n_train", status.get("n_samples"))
                out["champion"] = {
                    "version": status.get("feature_version") or status.get("version"),
                    "metrics": status.get("metrics") or {},
                }
            fi = getattr(learner, "feature_importance", None)
            if isinstance(fi, dict) and fi:
                out["feature_importance"] = [
                    {"feature": k, "importance": float(v)}
                    for k, v in sorted(fi.items(), key=lambda x: -float(x[1]))[:20]
                ]
    except Exception as e:
        out["message"] = f"learner unavailable: {e}"
    report_path = ROOT / "engine" / "ml" / "ensemble_report.json"
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text())
            chal = report.get("challenger") or {}
            out["challenger"] = {
                "version": "ensemble",
                "metrics": {
                    "brier": chal.get("brier"),
                    "auc": chal.get("auc"),
                    "log_loss": chal.get("log_loss"),
                },
                "promoted": report.get("promoted"),
            }
        except Exception:
            pass
    try:
        from engine.ml.forecast import status as forecast_status
        out["forecast"] = forecast_status()
    except Exception:
        pass
    ablation = ROOT / "engine" / "ml" / "forecast_ablation.json"
    if ablation.exists():
        try:
            out["forecast_ablation"] = json.loads(ablation.read_text())
        except Exception:
            pass
    try:
        from engine.drift import live_vs_backtest
        out["drift"] = {"status": "display_only", "psi": None, "hit_rate": live_vs_backtest([], []), "gates_scanning": False}
    except Exception:
        pass
    return out


@app.get("/api/risk")
def api_risk():
    open_count = 0
    open_pairs = []
    try:
        rows = get_signals(limit=200) or []
        pending = [
            r for r in rows
            if str(r.get("outcome") or "pending").lower() in ("", "pending", "none", "open")
            and _is_live_signal(r)
        ]
        open_count = len(pending)
        open_pairs = sorted({str(r.get("pair")) for r in pending if r.get("pair")})
    except Exception:
        pass
    return {
        "ok": True,
        "open_count": open_count,
        "daily_trade_count": None,
        "open_pairs": open_pairs,
        "exposure_note": "Warnings only — never block scanning (non-negotiable)",
    }


@app.get("/api/calendar")
def api_calendar():
    try:
        from engine.calendar_feed import fetch_calendar
        return fetch_calendar()
    except Exception as e:
        return {
            "ok": True,
            "unavailable": True,
            "events": [],
            "message": f"calendar unavailable ({e.__class__.__name__})",
        }


@app.post("/api/ml/ensemble/evaluate")
def api_ensemble_evaluate():
    """Heavy, on demand. Refuses if another heavy job holds the lock."""
    try:
        from engine.ml.ensemble import run_and_store
        return run_and_store()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/regime")
def api_regime(pair: str = "EURUSD=X"):
    try:
        from data.candles import load_candles
        from engine.regime import classify_regime
        df = load_candles(pair, "1h", period="60d")
        if df is None or len(df) == 0:
            return {"ok": False, "reason": "no candles"}
        col = "Close" if "Close" in df.columns else df.columns[-1]
        return classify_regime(df[col])
    except Exception as e:
        return {"ok": False, "reason": str(e)}


@app.get("/api/volatility")
def api_volatility(pair: str = "EURUSD=X"):
    try:
        from data.candles import load_candles
        from engine.volatility import forecast_vol
        df = load_candles(pair, "1h", period="60d")
        if df is None or len(df) == 0:
            return {"ok": False, "reason": "no candles"}
        col = "Close" if "Close" in df.columns else df.columns[-1]
        return forecast_vol(df[col])
    except Exception as e:
        return {"ok": False, "reason": str(e)}


# --- Serve React SPA (production build in frontend/dist) ---
# Vite content-hashes every file under assets/ (e.g. index-Bx7f2a.js), so those
# files are immutable: any change produces a new filename. That makes it safe
# to cache them in the browser for a year. index.html is NOT hashed, so it
# must always be revalidated or a deploy won't show up for returning visitors.
_IMMUTABLE_CACHE = "public, max-age=31536000, immutable"
_NO_CACHE = "no-cache, must-revalidate"


class _CachedStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = _IMMUTABLE_CACHE
        return response


if DIST.exists() and (DIST / "index.html").exists():
    assets_dir = DIST / "assets"
    if assets_dir.exists():
        app.mount(
            "/assets", _CachedStaticFiles(directory=str(assets_dir)), name="assets"
        )

    @app.get("/")
    def spa_index():
        return FileResponse(DIST / "index.html", headers={"Cache-Control": _NO_CACHE})

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        # Do not swallow API / WS
        if full_path.startswith("api") or full_path.startswith("ws"):
            raise HTTPException(404, "Not found")
        candidate = DIST / full_path
        if candidate.is_file():
            # Anything outside /assets (favicon, manifest, etc.) is not
            # content-hashed, so keep it revalidating rather than immutable.
            return FileResponse(candidate, headers={"Cache-Control": _NO_CACHE})
        return FileResponse(DIST / "index.html", headers={"Cache-Control": _NO_CACHE})


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("api.main:app", host="0.0.0.0", port=port, reload=False)
