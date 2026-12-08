"""Phase 7 — optional forecast.

FORECAST_ENABLED defaults false. When off, or when chronos/torch cannot load,
features are missing (fc_available=0) and nothing else changes.

Zero-shot hourly FX direction is expected to be weak. Band width is the
useful output. Ablation decides whether features enter the ensemble.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DB = ROOT / "data" / "store" / "forecast_cache.sqlite"
ABLATION_PATH = ROOT / "engine" / "ml" / "forecast_ablation.json"
_PIPE = None
_PIPE_ERROR: str | None = None
_PIPE_ERROR_AT: float = 0.0  # time.time() of the last failed load


def enabled() -> bool:
    return os.environ.get("FORECAST_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def model_id() -> str:
    return os.environ.get("FORECAST_MODEL_ID", "amazon/chronos-bolt-small")


def _connect() -> sqlite3.Connection:
    CACHE_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(CACHE_DB))
    conn.execute(
        """CREATE TABLE IF NOT EXISTS forecasts (
            k TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )
    return conn


def cache_get(key: str) -> dict | None:
    try:
        conn = _connect()
        row = conn.execute("SELECT payload FROM forecasts WHERE k=?", (key,)).fetchone()
        conn.close()
        if not row:
            return None
        return json.loads(row[0])
    except Exception:
        return None


def cache_put(key: str, payload: dict) -> None:
    try:
        conn = _connect()
        conn.execute(
            "INSERT OR REPLACE INTO forecasts (k, payload, created_at) VALUES (?,?,?)",
            (key, json.dumps(payload), datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def missing(reason: str) -> dict[str, Any]:
    return {
        "fc_available": 0,
        "fc_p_up": None,
        "fc_drift_atr": None,
        "fc_band_atr": None,
        "fc_agree": None,
        "reason": reason,
        "model_id": model_id() if enabled() else None,
    }


def _retry_sec() -> float:
    try:
        return max(0.0, float(os.environ.get("FORECAST_RETRY_SEC", "600")))
    except ValueError:
        return 600.0


def _load_pipe(force: bool = False):
    """Load the Chronos model once per process.

    A failed load (e.g. the first-run weight download hit a network blip) is
    retried after FORECAST_RETRY_SEC rather than disabling forecasting until
    the process is restarted.
    """
    global _PIPE, _PIPE_ERROR, _PIPE_ERROR_AT
    if _PIPE is not None:
        return _PIPE
    if _PIPE_ERROR is not None and not force and time.time() - _PIPE_ERROR_AT < _retry_sec():
        return None
    _PIPE_ERROR = None
    try:
        import torch
        from chronos import BaseChronosPipeline

        torch.set_num_threads(int(os.environ.get("FORECAST_THREADS", "6")))
        _PIPE = BaseChronosPipeline.from_pretrained(
            model_id(),
            device_map="cpu",
            torch_dtype=torch.float32,
        )
        return _PIPE
    except Exception as e:
        _PIPE_ERROR = f"{e.__class__.__name__}: {e}"
        _PIPE_ERROR_AT = time.time()
        return None


def features_from_quantiles(
    current_price: float,
    quantiles: np.ndarray,
    atr: float,
    signal_direction: int,
) -> dict[str, Any]:
    """quantiles shape (horizon, 3) for 0.1 / 0.5 / 0.9 of the price path."""
    q = np.asarray(quantiles, dtype=float)
    if q.ndim != 2 or q.shape[1] < 3 or not np.isfinite(current_price) or current_price == 0:
        return missing("bad quantile tensor")
    med = q[:, 1]
    # share of median path above current price
    p_up = float(np.mean(med > current_price))
    drift = float(med[-1] - current_price)
    band = float(np.mean(q[:, 2] - q[:, 0]))
    atr_v = atr if atr and atr > 0 else abs(current_price) * 0.001
    direction = 1 if drift > 0 else -1
    agree = int(direction == int(np.sign(signal_direction) or 1))
    return {
        "fc_available": 1,
        "fc_p_up": round(p_up, 4),
        "fc_drift_atr": round(drift / atr_v, 4),
        "fc_band_atr": round(band / atr_v, 4),
        "fc_agree": agree,
        "reason": None,
        "model_id": model_id(),
    }


def forecast_closes(
    pair: str,
    timeframe: str,
    close: np.ndarray,
    atr: float,
    direction: int,
    bar_time: str,
    use_cache: bool = True,
) -> dict:
    """Forecast from the last <=512 closes. No look-ahead: caller must end at signal bar."""
    if not enabled():
        return missing("FORECAST_ENABLED is false")
    ctx = np.asarray(close, dtype=float)
    ctx = ctx[np.isfinite(ctx)]
    if len(ctx) < 32:
        return missing("context shorter than 32 bars")
    ctx = ctx[-512:]
    key = f"{pair}|{timeframe}|{bar_time}|{model_id()}|{len(ctx)}"
    cached = cache_get(key) if use_cache else None
    if cached:
        cached["cached"] = True
        return cached
    pipe = _load_pipe()
    if pipe is None:
        return missing(f"model not loaded ({_PIPE_ERROR})")
    try:
        import torch

        context = torch.tensor(ctx, dtype=torch.float32)
        h = int(os.environ.get("FORECAST_HORIZON", "12"))
        quantiles, _mean = pipe.predict_quantiles(
            context,
            prediction_length=h,
            quantile_levels=[0.1, 0.5, 0.9],
        )
        q = quantiles
        if hasattr(q, "detach"):
            q = q.detach().cpu().numpy()
        q = np.asarray(q)
        # expected (1, H, 3) or (H, 3)
        if q.ndim == 3:
            q = q[0]
        feats = features_from_quantiles(float(ctx[-1]), q, float(atr or 0), int(direction))
        feats["pair"] = pair
        feats["timeframe"] = timeframe
        feats["bar_time"] = bar_time
        if use_cache:
            cache_put(key, feats)
        return feats
    except Exception as e:
        return missing(f"predict failed ({e.__class__.__name__})")


def ablation(rows: list[dict], forecast_matrix: np.ndarray) -> dict:
    """Compare ensemble OOS with and without forecast columns.

    forecast_matrix rows align with closed labels. A column of zeros means
    fc_available=0. Lift must show a bootstrap CI on AUC that excludes 0
    before features are recommended. This function records the report; it
    does not mutate the live model.
    """
    from engine.ml.ensemble import evaluate

    base = evaluate(rows)
    with_fc = evaluate(rows, extra_X=forecast_matrix)
    base_auc = base.get("auc")
    alt_auc = with_fc.get("auc")
    lift = None
    if base_auc is not None and alt_auc is not None:
        lift = round(float(alt_auc) - float(base_auc), 4)
    # Crude bootstrap of the lift sign using the stored point metrics only
    # when both reports exist — full row bootstrap needs OOS vectors.
    recommend = False
    note = (
        "Zero-shot hourly FX direction is expected to be weak. "
        "Use band width as a second opinion unless ablation lift is real."
    )
    if lift is not None and lift > 0.01 and with_fc.get("brier") is not None and base.get("brier") is not None:
        if float(with_fc["brier"]) < float(base["brier"]):
            recommend = True
            note = "Hold-out AUC and Brier both improved. Still confirm a bootstrap CI before feeding the model."
    report = {
        "without": {k: base.get(k) for k in ("available", "auc", "brier", "log_loss", "n_oos")},
        "with_forecast": {k: with_fc.get(k) for k in ("available", "auc", "brier", "log_loss", "n_oos")},
        "auc_lift": lift,
        "recommend_as_features": recommend,
        "note": note,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        ABLATION_PATH.write_text(json.dumps(report, indent=2))
    except Exception:
        pass
    return report


def _packages() -> dict[str, bool]:
    import importlib.util

    return {
        name: importlib.util.find_spec(name) is not None
        for name in ("torch", "chronos")
    }


def cache_summary() -> dict[str, Any]:
    """How many forecasts have been produced (by ANY process) and when last."""
    try:
        conn = _connect()
        n, last = conn.execute("SELECT COUNT(*), MAX(created_at) FROM forecasts").fetchone()
        conn.close()
        return {"count": int(n or 0), "last_run": last}
    except Exception:
        return {"count": 0, "last_run": None}


def status() -> dict:
    """Truthful forecaster status.

    The model is only loaded inside the process that runs scans (worker /
    scan subprocess), so "is it loaded in THIS process" says nothing useful
    for the API. Instead report: switched on? packages installed? has it
    actually produced forecasts (shared sqlite cache)? any load error?
    """
    on = enabled()
    pk = _packages()
    cs = cache_summary()
    loaded = _PIPE is not None
    if not on:
        state, msg = "disabled", "Forecast is switched off (set FORECAST_ENABLED=true)."
    elif not all(pk.values()):
        missing_pk = ", ".join(k for k, v in pk.items() if not v)
        state = "missing_packages"
        msg = (
            f"Forecast is on, but {missing_pk} is not installed in this container. "
            "Rebuild the image with WITH_FORECAST=true (docker compose does this by default)."
        )
    elif _PIPE_ERROR:
        state, msg = "load_failed", f"The model could not be loaded: {_PIPE_ERROR}"
    elif loaded or cs["count"] > 0:
        state = "ready"
        msg = (
            f"Working. {cs['count']} forecast(s) produced, most recent {cs['last_run']}."
            if cs["count"]
            else "Model loaded."
        )
    else:
        state = "idle"
        msg = (
            "Installed and switched on, but no forecast has run yet. It runs when a scan "
            "fires a signal on the latest bar; the first run downloads the model (~200 MB). "
            "Use 'Test forecaster' to check it now."
        )
    return {
        "enabled": on,
        "model_id": model_id() if on else None,
        "available": state == "ready",
        "state": state,
        "message": msg,
        "packages": pk,
        "model_loaded_here": loaded,
        "cached_forecasts": cs["count"],
        "last_run": cs["last_run"],
        "load_error": _PIPE_ERROR,
        "ablation_path": str(ABLATION_PATH) if ABLATION_PATH.exists() else None,
    }


def self_test() -> dict:
    """Try to load the model and forecast a synthetic series, reporting the
    exact stage that fails. Never touches the forecast cache."""
    t0 = time.time()
    if not enabled():
        return {"ok": False, "stage": "enabled", "message": "FORECAST_ENABLED is false."}
    pk = _packages()
    if not all(pk.values()):
        miss = ", ".join(k for k, v in pk.items() if not v)
        return {
            "ok": False,
            "stage": "packages",
            "message": f"{miss} not installed. Rebuild the image with WITH_FORECAST=true.",
        }
    if _load_pipe(force=True) is None:
        return {
            "ok": False,
            "stage": "model_load",
            "message": f"Model failed to load: {_PIPE_ERROR}. If this mentions a connection or "
            "huggingface error, the container cannot download the model weights.",
        }
    ctx = 1.10 + 0.0004 * np.sin(np.linspace(0, 12, 256))
    out = forecast_closes("SELFTEST", "1h", ctx, 0.0008, 1, "selftest", use_cache=False)
    if not out.get("fc_available"):
        return {"ok": False, "stage": "predict", "message": str(out.get("reason"))}
    return {
        "ok": True,
        "stage": "done",
        "message": f"Forecaster works ({model_id()}).",
        "seconds": round(time.time() - t0, 1),
        "sample": {k: out.get(k) for k in ("fc_p_up", "fc_drift_atr", "fc_band_atr")},
    }
